import ast
import asyncio
import copy
import operator
import re
import time
from collections.abc import Callable
from typing import Any

from app.core.config import settings
from app.services.engine.nodes.base import BaseNode

MAX_CODE_LENGTH = 10_000
MAX_AST_NODES = 1_000
MAX_STEPS = 10_000
MAX_DEPTH = 50
MAX_COLLECTION_SIZE = 100_000
MAX_STRING_LENGTH = 100_000
MAX_INT_BITS = 4_096
MAX_INT_STR_DIGITS = 1_000
MAX_EXPONENT = 1_000
MAX_SHIFT = 1_000
MAX_FORMAT_WIDTH = 1_000
MAX_FORMAT_SPEC_LENGTH = 32
MAX_TIMEOUT_SECONDS = 30.0
MAX_OUTPUT_SIZE = 1_000_000


def _check_result_size(value: Any) -> Any:
    if isinstance(value, int) and not isinstance(value, bool):
        if value.bit_length() > MAX_INT_BITS:
            raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")
    elif isinstance(value, str):
        if len(value) > MAX_STRING_LENGTH:
            raise ValueError(f"String exceeds maximum length of {MAX_STRING_LENGTH}")
    elif isinstance(value, (list, tuple, set, dict)):
        if len(value) > MAX_COLLECTION_SIZE:
            raise ValueError(f"Collection exceeds maximum size of {MAX_COLLECTION_SIZE}")
    return value


def _check_output_size(value: Any) -> None:
    """Reject a result that is too big once it is written out as JSON.

    The per-collection limits do not see shared references: `a = [a, a]` repeated 40
    times is tiny in memory but has 2**40 items when saved. This walk counts every
    item again each time it is reached (no memo), so aliasing and cycles hit the limit.
    """
    budget = MAX_OUTPUT_SIZE
    stack = [value]
    while stack:
        item = stack.pop()
        budget -= 1
        if isinstance(item, str):
            budget -= len(item)
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack.extend(item)
        if budget < 0:
            raise ValueError(f"Result is too large (limit is {MAX_OUTPUT_SIZE} values)")


def _safe_int(value: Any = 0, *args: Any) -> int:
    if isinstance(value, str) and len(value.strip()) > MAX_INT_STR_DIGITS:
        raise ValueError(f"Integer string exceeds maximum length of {MAX_INT_STR_DIGITS} digits")
    result = int(value, *args)
    _check_result_size(result)
    return result


def _safe_str(value: Any = "") -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > MAX_INT_BITS:
        raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")
    result = str(value)
    _check_result_size(result)
    return result


def _safe_range(*args: int) -> range:
    r = range(*args)
    if len(r) > MAX_COLLECTION_SIZE:
        raise ValueError(f"range() size exceeds maximum of {MAX_COLLECTION_SIZE}")
    return r


def _safe_list(iterable: Any = ()) -> list[Any]:
    result = list(iterable)
    if len(result) > MAX_COLLECTION_SIZE:
        raise ValueError(f"list size exceeds maximum of {MAX_COLLECTION_SIZE}")
    return result


def _safe_set(iterable: Any = ()) -> set[Any]:
    result = set(iterable)
    if len(result) > MAX_COLLECTION_SIZE:
        raise ValueError(f"set size exceeds maximum of {MAX_COLLECTION_SIZE}")
    return result


def _safe_tuple(iterable: Any = ()) -> tuple[Any, ...]:
    result = tuple(iterable)
    if len(result) > MAX_COLLECTION_SIZE:
        raise ValueError(f"tuple size exceeds maximum of {MAX_COLLECTION_SIZE}")
    return result


def _safe_dict(*args: Any, **kwargs: Any) -> dict[Any, Any]:
    result = dict(*args, **kwargs)
    if len(result) > MAX_COLLECTION_SIZE:
        raise ValueError(f"dict size exceeds maximum of {MAX_COLLECTION_SIZE}")
    return result


def _safe_str_replace(s: str, old: str, new: str, count: int = -1) -> str:
    if not isinstance(old, str) or not isinstance(new, str) or not isinstance(count, int):
        return s.replace(old, new, count)
    if old == "":
        replacements = len(s) + 1 if count < 0 else min(count, len(s) + 1)
    else:
        occurrences = s.count(old)
        replacements = occurrences if count < 0 else min(count, occurrences)
    projected_len = len(s) + replacements * (len(new) - len(old))
    if projected_len > MAX_STRING_LENGTH:
        raise ValueError(f"String replace result exceeds maximum length of {MAX_STRING_LENGTH}")
    return s.replace(old, new, count)


def _safe_str_join(sep: str, iterable: Any) -> str:
    parts: list[str] = []
    total_len = 0
    for item in iterable:
        if len(parts) >= MAX_COLLECTION_SIZE:
            raise ValueError(f"join() input exceeds maximum size of {MAX_COLLECTION_SIZE}")
        if not isinstance(item, str):
            raise TypeError(f"sequence item {len(parts)}: expected str instance")
        total_len += len(item)
        sep_overhead = len(sep) * len(parts)
        if total_len + sep_overhead > MAX_STRING_LENGTH:
            raise ValueError(f"String join result exceeds maximum length of {MAX_STRING_LENGTH}")
        parts.append(item)
    return sep.join(parts)


def _safe_str_pad(method_name: str, s: str, width: Any, *args: Any) -> str:
    if isinstance(width, int) and width > MAX_STRING_LENGTH:
        raise ValueError(f"String padding width exceeds maximum length of {MAX_STRING_LENGTH}")
    result = getattr(s, method_name)(width, *args)
    _check_result_size(result)
    return result


def _safe_list_append(lst: list[Any], item: Any) -> None:
    if len(lst) >= MAX_COLLECTION_SIZE:
        raise ValueError(f"list exceeds maximum size of {MAX_COLLECTION_SIZE}")
    lst.append(item)


def _safe_list_insert(lst: list[Any], index: int, item: Any) -> None:
    if len(lst) >= MAX_COLLECTION_SIZE:
        raise ValueError(f"list exceeds maximum size of {MAX_COLLECTION_SIZE}")
    lst.insert(index, item)


def _safe_list_extend(lst: list[Any], iterable: Any) -> None:
    extra = _safe_list(iterable)
    if len(lst) + len(extra) > MAX_COLLECTION_SIZE:
        raise ValueError(f"list exceeds maximum size of {MAX_COLLECTION_SIZE}")
    lst.extend(extra)


def _safe_dict_update(d: dict[Any, Any], *args: Any, **kwargs: Any) -> None:
    extra = _safe_dict(*args, **kwargs)
    new_keys = sum(1 for k in extra if k not in d)
    if len(d) + new_keys > MAX_COLLECTION_SIZE:
        raise ValueError(f"dict exceeds maximum size of {MAX_COLLECTION_SIZE}")
    d.update(extra)


def _safe_dict_setdefault(d: dict[Any, Any], key: Any, default: Any = None) -> Any:
    if key not in d and len(d) >= MAX_COLLECTION_SIZE:
        raise ValueError(f"dict exceeds maximum size of {MAX_COLLECTION_SIZE}")
    return d.setdefault(key, default)


def _safe_set_add(s: set[Any], item: Any) -> None:
    if item not in s and len(s) >= MAX_COLLECTION_SIZE:
        raise ValueError(f"set exceeds maximum size of {MAX_COLLECTION_SIZE}")
    s.add(item)


def _safe_set_union(s: set[Any], *others: Any) -> set[Any]:
    result = set(s)
    for other in others:
        for item in other:
            if item not in result:
                if len(result) >= MAX_COLLECTION_SIZE:
                    raise ValueError(f"set exceeds maximum size of {MAX_COLLECTION_SIZE}")
                result.add(item)
    return result


SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": _safe_dict,
    "enumerate": enumerate,
    "float": float,
    "int": _safe_int,
    "len": len,
    "list": _safe_list,
    "max": max,
    "min": min,
    "range": _safe_range,
    "round": round,
    "set": _safe_set,
    "sorted": sorted,
    "str": _safe_str,
    "sum": sum,
    "tuple": _safe_tuple,
    "zip": zip,
}

SAFE_CONSTANTS: dict[str, Any] = {
    "None": None,
    "True": True,
    "False": False,
}

SAFE_METHOD_WRAPPERS: dict[tuple[type, str], Callable[..., Any]] = {
    (str, "replace"): _safe_str_replace,
    (str, "join"): _safe_str_join,
    (str, "ljust"): lambda s, w, *a: _safe_str_pad("ljust", s, w, *a),
    (str, "rjust"): lambda s, w, *a: _safe_str_pad("rjust", s, w, *a),
    (str, "center"): lambda s, w, *a: _safe_str_pad("center", s, w, *a),
    (str, "zfill"): lambda s, w: _safe_str_pad("zfill", s, w),
    (list, "append"): _safe_list_append,
    (list, "insert"): _safe_list_insert,
    (list, "extend"): _safe_list_extend,
    (dict, "update"): _safe_dict_update,
    (dict, "setdefault"): _safe_dict_setdefault,
    (set, "add"): _safe_set_add,
    (set, "union"): _safe_set_union,
}

ALLOWED_METHODS_BY_TYPE: dict[type, frozenset[str]] = {
    dict: frozenset(
        {"get", "keys", "values", "items", "copy", "pop", "setdefault", "update", "clear"}
    ),
    list: frozenset(
        {
            "append",
            "extend",
            "pop",
            "insert",
            "remove",
            "clear",
            "index",
            "count",
            "sort",
            "reverse",
            "copy",
        }
    ),
    set: frozenset(
        {
            "add",
            "remove",
            "discard",
            "pop",
            "clear",
            "union",
            "intersection",
            "difference",
            "symmetric_difference",
            "issubset",
            "issuperset",
            "copy",
        }
    ),
    str: frozenset(
        {
            "strip",
            "lstrip",
            "rstrip",
            "lower",
            "upper",
            "title",
            "capitalize",
            "casefold",
            "split",
            "rsplit",
            "splitlines",
            "join",
            "replace",
            "startswith",
            "endswith",
            "find",
            "rfind",
            "index",
            "rindex",
            "count",
            "isdigit",
            "isalpha",
            "isalnum",
            "isspace",
            "isupper",
            "islower",
            "removeprefix",
            "removesuffix",
            "zfill",
            "center",
            "ljust",
            "rjust",
        }
    ),
    tuple: frozenset({"count", "index"}),
}

BINARY_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.BitOr: operator.or_,
    ast.BitAnd: operator.and_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}

UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
    ast.Invert: operator.invert,
}

COMPARE_OPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}

ALLOWED_AST_NODES: tuple[type[ast.AST], ...] = (
    ast.Expression,
    ast.Module,
    ast.Expr,
    ast.Assign,
    ast.AugAssign,
    ast.If,
    ast.For,
    ast.While,
    ast.Break,
    ast.Continue,
    ast.Pass,
    ast.Constant,
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.Dict,
    ast.JoinedStr,
    ast.FormattedValue,
    ast.Name,
    ast.Load,
    ast.Store,
    ast.UnaryOp,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.Invert,
    ast.BinOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.BitOr,
    ast.BitAnd,
    ast.BitXor,
    ast.LShift,
    ast.RShift,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Is,
    ast.IsNot,
    ast.In,
    ast.NotIn,
    ast.IfExp,
    ast.Subscript,
    ast.Slice,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.comprehension,
    ast.Attribute,
    ast.Call,
    ast.keyword,
    ast.Starred,
)

ALL_ALLOWED_METHOD_NAMES: frozenset[str] = frozenset().union(*ALLOWED_METHODS_BY_TYPE.values())


class _BreakSignal(Exception):
    pass


class _ContinueSignal(Exception):
    pass


def _validate_ast(tree: ast.AST) -> None:
    """Validate that an AST uses only the allowlisted safe Python subset."""
    node_count = 0
    for node in ast.walk(tree):
        node_count += 1
        if node_count > MAX_AST_NODES:
            raise ValueError(f"Code exceeds maximum AST node limit of {MAX_AST_NODES}")

        if not isinstance(node, ALLOWED_AST_NODES):
            raise ValueError(f"Disallowed syntax: '{type(node).__name__}' is not permitted")

        if isinstance(node, ast.Constant):
            if node.value is not None and not isinstance(node.value, (int, float, str, bool)):
                raise ValueError(
                    f"Disallowed constant type: '{type(node.value).__name__}' is not permitted"
                )
            _check_result_size(node.value)

        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError(f"Disallowed identifier: '{node.id}'")

        if isinstance(node, ast.Attribute):
            if not isinstance(node.ctx, ast.Load):
                raise ValueError("Attribute assignment or deletion is not permitted")
            if node.attr.startswith("_") or node.attr not in ALL_ALLOWED_METHOD_NAMES:
                raise ValueError(f"Disallowed attribute access: '{node.attr}'")

        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in SAFE_BUILTINS:
                    raise ValueError(f"Disallowed function call: '{node.func.id}'")
            elif not isinstance(node.func, ast.Attribute):
                raise ValueError("Only built-in functions and allowed methods may be called")

        if isinstance(node, ast.comprehension) and node.is_async:
            raise ValueError("Disallowed syntax: async comprehensions are not permitted")

        if isinstance(node, ast.keyword) and node.arg is not None and node.arg.startswith("_"):
            raise ValueError(f"Disallowed keyword argument: '{node.arg}'")


class _RestrictedInterpreter:
    """Evaluates a validated AST subset with bounded steps, sizes, and wall-clock deadline."""

    def __init__(self, env: dict[str, Any], deadline: float) -> None:
        self.scopes: list[dict[str, Any]] = [env]
        self.deadline = deadline
        self.steps = 0
        self.depth = 0

    def _tick(self) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise ValueError(f"Code execution exceeded maximum step limit of {MAX_STEPS}")
        if time.monotonic() > self.deadline:
            raise TimeoutError("Code execution exceeded timeout")

    def _lookup(self, name: str) -> Any:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        if name in SAFE_CONSTANTS:
            return SAFE_CONSTANTS[name]
        if name in SAFE_BUILTINS:
            return SAFE_BUILTINS[name]
        raise ValueError(f"Disallowed or undefined identifier: '{name}'")

    def _assign(self, target: ast.AST, value: Any) -> None:
        if isinstance(target, ast.Name):
            if target.id in SAFE_CONSTANTS:
                raise ValueError(f"Cannot assign to constant '{target.id}'")
            self.scopes[-1][target.id] = value
            return

        if isinstance(target, (ast.Tuple, ast.List)):
            items = _safe_list(value)
            elts = target.elts
            starred_indices = [i for i, e in enumerate(elts) if isinstance(e, ast.Starred)]
            if len(starred_indices) > 1:
                raise ValueError("Multiple starred expressions in assignment")
            if not starred_indices:
                if len(items) != len(elts):
                    raise ValueError(f"Cannot unpack {len(items)} values into {len(elts)} targets")
                for sub_target, sub_val in zip(elts, items, strict=True):
                    self._assign(sub_target, sub_val)
                return
            star_idx = starred_indices[0]
            min_len = len(elts) - 1
            if len(items) < min_len:
                raise ValueError(
                    f"Not enough values to unpack (expected at least {min_len}, got {len(items)})"
                )
            before = items[:star_idx]
            middle_len = len(items) - min_len
            middle = items[star_idx : star_idx + middle_len]
            after = items[star_idx + middle_len :]
            for i, sub_target in enumerate(elts):
                if i < star_idx:
                    self._assign(sub_target, before[i])
                elif i == star_idx:
                    assert isinstance(sub_target, ast.Starred)
                    self._assign(sub_target.value, middle)
                else:
                    self._assign(sub_target, after[i - star_idx - 1])
            return

        if isinstance(target, ast.Subscript):
            container = self.eval_node(target.value)
            if not isinstance(container, (dict, list)):
                raise ValueError("Item assignment is only supported on dict and list")
            key = self._eval_slice(target.slice)
            container[key] = value
            _check_result_size(container)
            return

        raise ValueError(f"Disallowed assignment target: '{type(target).__name__}'")

    def _check_binop_limits(self, op: ast.operator, left: Any, right: Any) -> None:
        is_int_left = isinstance(left, int) and not isinstance(left, bool)
        is_int_right = isinstance(right, int) and not isinstance(right, bool)

        if isinstance(op, ast.Add):
            if is_int_left and is_int_right:
                if max(left.bit_length(), right.bit_length()) + 1 > MAX_INT_BITS:
                    raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")
            elif isinstance(left, str) and isinstance(right, str):
                if len(left) + len(right) > MAX_STRING_LENGTH:
                    raise ValueError(f"String exceeds maximum length of {MAX_STRING_LENGTH}")
            elif isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
                if len(left) + len(right) > MAX_COLLECTION_SIZE:
                    raise ValueError(f"Collection exceeds maximum size of {MAX_COLLECTION_SIZE}")
        elif isinstance(op, ast.Sub):
            if is_int_left and is_int_right:
                if max(left.bit_length(), right.bit_length()) + 1 > MAX_INT_BITS:
                    raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")
        elif isinstance(op, ast.Mult):
            if is_int_left and is_int_right:
                if (
                    left != 0
                    and right != 0
                    and left.bit_length() + right.bit_length() > MAX_INT_BITS
                ):
                    raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")
            elif isinstance(left, str) and isinstance(right, int):
                if len(left) * max(right, 0) > MAX_STRING_LENGTH:
                    raise ValueError(f"String exceeds maximum length of {MAX_STRING_LENGTH}")
            elif isinstance(right, str) and isinstance(left, int):
                if len(right) * max(left, 0) > MAX_STRING_LENGTH:
                    raise ValueError(f"String exceeds maximum length of {MAX_STRING_LENGTH}")
            elif isinstance(left, (list, tuple)) and isinstance(right, int):
                if len(left) * max(right, 0) > MAX_COLLECTION_SIZE:
                    raise ValueError(f"Collection exceeds maximum size of {MAX_COLLECTION_SIZE}")
            elif isinstance(right, (list, tuple)) and isinstance(left, int):
                if len(right) * max(left, 0) > MAX_COLLECTION_SIZE:
                    raise ValueError(f"Collection exceeds maximum size of {MAX_COLLECTION_SIZE}")
        elif isinstance(op, ast.Mod):
            if isinstance(left, str):
                raise ValueError("String modulo formatting (%) is not permitted; use f-strings")
        elif isinstance(op, ast.Pow):
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                if abs(right) > MAX_EXPONENT:
                    raise ValueError(f"Exponent exceeds maximum allowed value of {MAX_EXPONENT}")
                if is_int_left and is_int_right and abs(left) > 1 and right > 0:
                    if left.bit_length() * right > MAX_INT_BITS:
                        raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")
                if is_int_left and abs(left) > 10_000 and abs(right) > 20:
                    raise ValueError("Power operation base and exponent are too large")
        elif isinstance(op, ast.LShift):
            if isinstance(right, int):
                if right < 0 or right > MAX_SHIFT:
                    raise ValueError(f"Bit shift exceeds maximum allowed value of {MAX_SHIFT}")
                if is_int_left and left != 0 and left.bit_length() + right > MAX_INT_BITS:
                    raise ValueError(f"Integer exceeds maximum size of {MAX_INT_BITS} bits")

    def _run_binop(self, op: ast.operator, left: Any, right: Any) -> Any:
        bin_fn = BINARY_OPS.get(type(op))
        if bin_fn is None:
            raise ValueError(f"Disallowed binary operator: '{type(op).__name__}'")
        self._check_binop_limits(op, left, right)
        return _check_result_size(bin_fn(left, right))

    def _eval_slice(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Slice):
            lower = self.eval_node(node.lower) if node.lower is not None else None
            upper = self.eval_node(node.upper) if node.upper is not None else None
            step = self.eval_node(node.step) if node.step is not None else None
            return slice(lower, upper, step)
        return self.eval_node(node)

    def _eval_comprehension(
        self,
        generators: list[ast.comprehension],
        emit: Callable[[], None],
        gen_index: int = 0,
    ) -> None:
        if gen_index >= len(generators):
            emit()
            return

        gen = generators[gen_index]
        iterable = self.eval_node(gen.iter)
        for item in iterable:
            self._tick()
            self._assign(gen.target, item)
            passed = True
            for cond in gen.ifs:
                if not self.eval_node(cond):
                    passed = False
                    break
            if passed:
                self._eval_comprehension(generators, emit, gen_index + 1)

    def _exec_block(self, stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            self.exec_stmt(stmt)

    def exec_stmt(self, stmt: ast.stmt) -> None:
        self._tick()
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ValueError(f"Code execution exceeded maximum nesting depth of {MAX_DEPTH}")
        try:
            if isinstance(stmt, ast.Expr):
                self.eval_node(stmt.value)
            elif isinstance(stmt, ast.Assign):
                value = self.eval_node(stmt.value)
                for target in stmt.targets:
                    self._assign(target, value)
            elif isinstance(stmt, ast.AugAssign):
                rhs = self.eval_node(stmt.value)
                if isinstance(stmt.target, ast.Name):
                    lhs = self._lookup(stmt.target.id)
                    self._assign(stmt.target, self._run_binop(stmt.op, lhs, rhs))
                elif isinstance(stmt.target, ast.Subscript):
                    container = self.eval_node(stmt.target.value)
                    if not isinstance(container, (dict, list)):
                        raise ValueError("Item assignment is only supported on dict and list")
                    key = self._eval_slice(stmt.target.slice)
                    lhs = container[key]
                    container[key] = self._run_binop(stmt.op, lhs, rhs)
                else:
                    raise ValueError("Disallowed augmented assignment target")
            elif isinstance(stmt, ast.If):
                if self.eval_node(stmt.test):
                    self._exec_block(stmt.body)
                else:
                    self._exec_block(stmt.orelse)
            elif isinstance(stmt, ast.For):
                iterable = self.eval_node(stmt.iter)
                completed_normally = True
                for item in iterable:
                    self._tick()
                    self._assign(stmt.target, item)
                    try:
                        self._exec_block(stmt.body)
                    except _ContinueSignal:
                        continue
                    except _BreakSignal:
                        completed_normally = False
                        break
                if completed_normally and stmt.orelse:
                    self._exec_block(stmt.orelse)
            elif isinstance(stmt, ast.While):
                completed_normally = True
                while self.eval_node(stmt.test):
                    self._tick()
                    try:
                        self._exec_block(stmt.body)
                    except _ContinueSignal:
                        continue
                    except _BreakSignal:
                        completed_normally = False
                        break
                if completed_normally and stmt.orelse:
                    self._exec_block(stmt.orelse)
            elif isinstance(stmt, ast.Break):
                raise _BreakSignal()
            elif isinstance(stmt, ast.Continue):
                raise _ContinueSignal()
            elif isinstance(stmt, ast.Pass):
                pass
            else:
                raise ValueError(f"Disallowed statement: '{type(stmt).__name__}'")
        finally:
            self.depth -= 1

    def eval_node(self, node: ast.AST) -> Any:
        self._tick()
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ValueError(f"Code execution exceeded maximum nesting depth of {MAX_DEPTH}")
        try:
            if isinstance(node, ast.Expression):
                return self.eval_node(node.body)

            if isinstance(node, ast.Constant):
                return node.value

            if isinstance(node, ast.Name):
                return self._lookup(node.id)

            if isinstance(node, ast.List):
                result: list[Any] = []
                for elt in node.elts:
                    if isinstance(elt, ast.Starred):
                        _safe_list_extend(result, self.eval_node(elt.value))
                    else:
                        _safe_list_append(result, self.eval_node(elt))
                return result

            if isinstance(node, ast.Tuple):
                items: list[Any] = []
                for elt in node.elts:
                    if isinstance(elt, ast.Starred):
                        _safe_list_extend(items, self.eval_node(elt.value))
                    else:
                        _safe_list_append(items, self.eval_node(elt))
                return tuple(items)

            if isinstance(node, ast.Set):
                result_set: set[Any] = set()
                for elt in node.elts:
                    if isinstance(elt, ast.Starred):
                        for item in self.eval_node(elt.value):
                            _safe_set_add(result_set, item)
                    else:
                        _safe_set_add(result_set, self.eval_node(elt))
                return result_set

            if isinstance(node, ast.Dict):
                result_dict: dict[Any, Any] = {}
                for k_node, v_node in zip(node.keys, node.values, strict=True):
                    val = self.eval_node(v_node)
                    if k_node is None:
                        if not isinstance(val, dict):
                            raise ValueError("Dictionary unpacking requires a dict")
                        _safe_dict_update(result_dict, val)
                    else:
                        key = self.eval_node(k_node)
                        if key not in result_dict and len(result_dict) >= MAX_COLLECTION_SIZE:
                            raise ValueError(f"dict exceeds maximum size of {MAX_COLLECTION_SIZE}")
                        result_dict[key] = val
                return result_dict

            if isinstance(node, ast.JoinedStr):
                parts: list[str] = []
                total_len = 0
                for v in node.values:
                    part = _safe_str(self.eval_node(v))
                    total_len += len(part)
                    if total_len > MAX_STRING_LENGTH:
                        raise ValueError(f"String exceeds maximum length of {MAX_STRING_LENGTH}")
                    parts.append(part)
                return "".join(parts)

            if isinstance(node, ast.FormattedValue):
                val = self.eval_node(node.value)
                if node.conversion == 115:  # !s
                    val = _safe_str(val)
                elif node.conversion == 114:  # !r
                    if not isinstance(
                        val, (int, float, str, bool, type(None), list, dict, tuple, set)
                    ):
                        raise ValueError("Disallowed conversion target")
                    val = _check_result_size(repr(val))
                elif node.conversion == 97:  # !a
                    if not isinstance(
                        val, (int, float, str, bool, type(None), list, dict, tuple, set)
                    ):
                        raise ValueError("Disallowed conversion target")
                    val = _check_result_size(ascii(val))
                if node.format_spec is not None:
                    spec = str(self.eval_node(node.format_spec))
                    if len(spec) > MAX_FORMAT_SPEC_LENGTH:
                        raise ValueError("Format specification is too long")
                    for num_token in re.findall(r"\d+", spec):
                        if len(num_token) > 4 or int(num_token) > MAX_FORMAT_WIDTH:
                            raise ValueError(f"Format width exceeds maximum of {MAX_FORMAT_WIDTH}")
                    if not isinstance(val, (int, float, str, bool)):
                        raise ValueError("Format specifiers are only allowed on primitive values")
                    return _check_result_size(format(val, spec))
                return _safe_str(val)

            if isinstance(node, ast.UnaryOp):
                unary_fn = UNARY_OPS.get(type(node.op))
                if unary_fn is None:
                    raise ValueError(f"Disallowed unary operator: '{type(node.op).__name__}'")
                return _check_result_size(unary_fn(self.eval_node(node.operand)))

            if isinstance(node, ast.BinOp):
                left = self.eval_node(node.left)
                right = self.eval_node(node.right)
                return self._run_binop(node.op, left, right)

            if isinstance(node, ast.BoolOp):
                if isinstance(node.op, ast.And):
                    val: Any = True
                    for v_node in node.values:
                        val = self.eval_node(v_node)
                        if not val:
                            return val
                    return val
                if isinstance(node.op, ast.Or):
                    val = False
                    for v_node in node.values:
                        val = self.eval_node(v_node)
                        if val:
                            return val
                    return val
                raise ValueError(f"Disallowed boolean operator: '{type(node.op).__name__}'")

            if isinstance(node, ast.Compare):
                left = self.eval_node(node.left)
                for cmp_op, comp_node in zip(node.ops, node.comparators, strict=True):
                    cmp_fn = COMPARE_OPS.get(type(cmp_op))
                    if cmp_fn is None:
                        raise ValueError(f"Disallowed comparison: '{type(cmp_op).__name__}'")
                    right = self.eval_node(comp_node)
                    if not cmp_fn(left, right):
                        return False
                    left = right
                return True

            if isinstance(node, ast.IfExp):
                if self.eval_node(node.test):
                    return self.eval_node(node.body)
                return self.eval_node(node.orelse)

            if isinstance(node, ast.Subscript):
                container = self.eval_node(node.value)
                index = self._eval_slice(node.slice)
                return container[index]

            if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
                items_out: list[Any] = []
                self.scopes.append({})
                try:

                    def _emit_list() -> None:
                        _safe_list_append(items_out, self.eval_node(node.elt))

                    self._eval_comprehension(node.generators, _emit_list)
                finally:
                    self.scopes.pop()
                return items_out

            if isinstance(node, ast.SetComp):
                set_out: set[Any] = set()
                self.scopes.append({})
                try:

                    def _emit_set() -> None:
                        _safe_set_add(set_out, self.eval_node(node.elt))

                    self._eval_comprehension(node.generators, _emit_set)
                finally:
                    self.scopes.pop()
                return set_out

            if isinstance(node, ast.DictComp):
                dict_out: dict[Any, Any] = {}
                self.scopes.append({})
                try:

                    def _emit_dict() -> None:
                        k = self.eval_node(node.key)
                        v = self.eval_node(node.value)
                        if k not in dict_out and len(dict_out) >= MAX_COLLECTION_SIZE:
                            raise ValueError(f"dict exceeds maximum size of {MAX_COLLECTION_SIZE}")
                        dict_out[k] = v

                    self._eval_comprehension(node.generators, _emit_dict)
                finally:
                    self.scopes.pop()
                return dict_out

            if isinstance(node, ast.Call):
                args: list[Any] = []
                for arg in node.args:
                    if isinstance(arg, ast.Starred):
                        _safe_list_extend(args, self.eval_node(arg.value))
                    else:
                        _safe_list_append(args, self.eval_node(arg))
                kwargs: dict[str, Any] = {}
                for kw in node.keywords:
                    if kw.arg is None:
                        kw_dict = self.eval_node(kw.value)
                        if not isinstance(kw_dict, dict):
                            raise ValueError("Keyword unpacking requires a dict")
                        for k in kw_dict:
                            if not isinstance(k, str) or k.startswith("_"):
                                raise ValueError("Disallowed keyword argument")
                        _safe_dict_update(kwargs, kw_dict)
                    else:
                        if kw.arg.startswith("_"):
                            raise ValueError(f"Disallowed keyword argument: '{kw.arg}'")
                        kwargs[kw.arg] = self.eval_node(kw.value)

                if isinstance(node.func, ast.Name):
                    fn = SAFE_BUILTINS.get(node.func.id)
                    if fn is None:
                        raise ValueError(f"Disallowed function call: '{node.func.id}'")
                    return _check_result_size(fn(*args, **kwargs))

                if isinstance(node.func, ast.Attribute):
                    obj = self.eval_node(node.func.value)
                    obj_type = type(obj)
                    allowed_methods = ALLOWED_METHODS_BY_TYPE.get(obj_type)
                    if allowed_methods is None or node.func.attr not in allowed_methods:
                        raise ValueError(
                            f"Disallowed method call '{node.func.attr}' on '{obj_type.__name__}'"
                        )
                    wrapper = SAFE_METHOD_WRAPPERS.get((obj_type, node.func.attr))
                    if wrapper is not None:
                        return _check_result_size(wrapper(obj, *args, **kwargs))
                    method = getattr(obj, node.func.attr)
                    return _check_result_size(method(*args, **kwargs))

                raise ValueError("Only built-in functions and allowed methods may be called")

            raise ValueError(f"Disallowed expression: '{type(node).__name__}'")
        finally:
            self.depth -= 1


def _run_restricted_code(
    code_str: str,
    input_data: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    if len(code_str) > MAX_CODE_LENGTH:
        raise ValueError(f"Code exceeds maximum length of {MAX_CODE_LENGTH} characters")

    try:
        expr_tree = ast.parse(code_str, mode="eval")
        is_expression = True
        tree: ast.AST = expr_tree
    except SyntaxError:
        is_expression = False
        try:
            tree = ast.parse(code_str, mode="exec")
        except SyntaxError as exc:
            raise ValueError(f"Syntax error in code: {exc.msg}") from None

    _validate_ast(tree)

    local_vars: dict[str, Any] = {"input_data": copy.deepcopy(input_data), "result": None}
    deadline = time.monotonic() + timeout_seconds
    interpreter = _RestrictedInterpreter(local_vars, deadline=deadline)

    if is_expression:
        assert isinstance(tree, ast.Expression)
        output = {"result": interpreter.eval_node(tree)}
    else:
        assert isinstance(tree, ast.Module)
        interpreter._exec_block(tree.body)
        if "result" in local_vars and local_vars["result"] is not None:
            output = {"result": local_vars["result"]}
        else:
            output = {k: v for k, v in local_vars.items() if k != "input_data"}

    _check_output_size(output)
    return output


class CodeNode(BaseNode):
    node_type = "code"

    async def execute(
        self,
        input_data: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        if not settings.ENABLE_CODE_NODE:
            raise ValueError("Code node is disabled. Set ENABLE_CODE_NODE=true to enable it.")

        raw_code = config.get("code", "")
        if not isinstance(raw_code, str):
            raise ValueError("Code configuration must be a string")
        code_str = raw_code.strip()
        if not code_str:
            return {"result": None}

        timeout_seconds = float(config.get("timeout_seconds", 5))
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0")
        timeout_seconds = min(timeout_seconds, MAX_TIMEOUT_SECONDS)

        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    _run_restricted_code,
                    code_str,
                    input_data,
                    timeout_seconds,
                ),
                timeout=timeout_seconds + 0.5,
            )
        except TimeoutError:
            raise TimeoutError(f"Code execution exceeded timeout of {timeout_seconds}s") from None
