import time

import pytest

from app.services.engine.nodes.code import CodeNode


@pytest.mark.asyncio
async def test_code_node_supports_safe_data_transformations():
    node = CodeNode()
    payload = {
        "users": [
            {"name": " Alice ", "score": 12, "active": True},
            {"name": "Bob", "score": 5, "active": False},
            {"name": "Cara", "score": 20, "active": True},
        ]
    }
    script = """
total = 0
names = []
for user in input_data["users"]:
    if not user.get("active"):
        continue
    total += user["score"]
    names.append(user["name"].strip().upper())
result = {
    "names": names,
    "total": total,
    "summary": f"{len(names)} active: {', '.join(names)}",
}
"""
    out = await node.execute(payload, {"code": script})
    assert out == {
        "result": {
            "names": ["ALICE", "CARA"],
            "total": 32,
            "summary": "2 active: ALICE, CARA",
        }
    }


@pytest.mark.asyncio
async def test_code_node_does_not_mutate_caller_input_data():
    node = CodeNode()
    payload = {"items": [1, 2], "meta": {"ok": True}}
    await node.execute(
        payload,
        {"code": "input_data['items'].append(3)\ninput_data['meta']['ok'] = False\nresult = True"},
    )
    assert payload == {"items": [1, 2], "meta": {"ok": True}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bypass_code",
    [
        # Attribute-chain MRO / subclass escapes
        "().__class__.__mro__",
        "().__class__.__mro__[1].__subclasses__()",
        "''.__class__.__base__.__subclasses__()",
        "[].__class__.__bases__[0].__subclasses__()",
        "[c for c in ().__class__.__base__.__subclasses__() if c.__name__ == 'type']",
        # Dunder attribute access inside f-strings and comprehensions
        "f'{().__class__}'",
        "f'{input_data.__class__.__mro__}'",
        "[x.__doc__ for x in [1]]",
        "{k: k.__class__ for k in ['a']}",
        "{x.__repr__() for x in [1]}",
        # Attribute read outside allowed method call
        "[].append.__self__",
        "d = {'a': 1}\nfn = d.get",
        # Format-string attribute traversal
        "'{0.__class__.__mro__}'.format('')",
        "'{0.__class__.__init__.__globals__}'.format(input_data)",
        "'{a}'.format_map({'a': 1})",
        # Disallowed builtin names (called, referenced, in f-strings, or in comprehensions)
        "__builtins__",
        "__import__",
        "type",
        "getattr",
        "vars",
        "globals",
        "dir",
        "f'{__builtins__}'",
        "[type for _ in [1]]",
        "getattr((), '__class__')",
        "getattr(__builtins__, '__import__')('os')",
        "__builtins__['__import__']('os')",
        # String concatenation attempting to assemble banned identifiers
        "getattr((), '__cl' + 'ass__')",
        "getattr(__builtins__, '__im' + 'port__')('o' + 's')",
        # Syntax and whitespace variants that bypass naive token checks
        "from os import path",
        "import\tos",
        "exec ('1 + 1')",
        "eval ('1 + 1')",
        "open ('/etc/passwd')",
        # Function, class, lambda, generator, and context-manager definitions
        "lambda x: x",
        "def f():\n    return 1",
        "class Exploit:\n    pass",
        "with open('/etc/passwd') as f:\n    result = f.read()",
        "(x for x in [1]).gi_frame",
        "().__reduce_ex__(4)",
    ],
)
async def test_code_node_blocks_sandbox_escape_attempts(bypass_code: str):
    node = CodeNode()
    start = time.monotonic()
    with pytest.raises(ValueError):
        await node.execute({"x": 1}, {"code": bypass_code})
    assert time.monotonic() - start < 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "resource_attack",
    [
        "i = 0\nwhile True:\n    i += 1",
        "x = 10**1000\nfor i in range(40):\n    x = x * x",
        "s = 'a' * 100000\nfor i in range(30):\n    s = s + s",
        "items = [0] * 100000\nitems = items * 100000",
        "('a' * 100000).replace('a', 'b' * 100000)",
        "'a'.ljust(10**9)",
        "'a'.rjust(10**9)",
        "'a'.center(10**9)",
        "'a'.zfill(10**9)",
        "f'{1:>{10**9}}'",
        "'%*d' % (10**9, 1)",
        "sum(range(10**9))",
        "list(range(10**7))",
        "max(range(10**9))",
        "str(10**5000)",
        "str((10**1000) * (10**1000))",
        "int('9' * 5000)",
        "int('9' * 1100)",
        "2 ** 10000",
        "1 << 10000",
        "'a' * 10000000",
    ],
)
async def test_code_node_enforces_size_and_step_limits_fast(resource_attack: str):
    node = CodeNode()
    start = time.monotonic()
    with pytest.raises(ValueError):
        await node.execute({}, {"code": resource_attack})
    assert time.monotonic() - start < 1.0
