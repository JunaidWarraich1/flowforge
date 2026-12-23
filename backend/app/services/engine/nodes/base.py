import re
from abc import ABC, abstractmethod
from typing import Any

# Largest text a single {placeholder} template may expand to.
MAX_INTERPOLATED_LENGTH = 5_000_000

# A placeholder is a path only: {$}, {$.user.name}, {count}. Any other brace, such as
# the braces of a JSON body, is ordinary text and must be left alone.
PLACEHOLDER = re.compile(r"\{\s*(\$(?:\.[\w-]+)*|[A-Za-z_][\w-]*(?:\.[\w-]+)*)\s*\}")


def check_value_size(value: Any, limit: int) -> int:
    """Return the size of a value written out as JSON, or raise if it is over limit.

    The size is one per item plus one per string character. Shared references are
    counted every time they are reached, because saving the value repeats them.
    """
    budget = limit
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
            raise ValueError(f"Result is too large (limit is {limit} values)")
    return limit - budget


def resolve_path(data: Any, path: str) -> Any:
    """Extract a value from nested dictionary/list using path like '$.user.name' or 'user.name'."""
    if not path:
        return data
    cleaned = path.strip()
    if cleaned.startswith("$."):
        cleaned = cleaned[2:]
    elif cleaned == "$":
        return data

    parts = cleaned.split(".")
    curr = data
    for part in parts:
        if curr is None:
            return None
        if isinstance(curr, dict):
            curr = curr.get(part)
        elif isinstance(curr, list):
            try:
                idx = int(part)
                curr = curr[idx] if 0 <= idx < len(curr) else None
            except ValueError:
                return None
        else:
            return None
    return curr


def interpolate_template(template_str: str, data: Any) -> str:
    """Interpolate placeholders like {$.user.name} or {count} inside a string."""
    if not isinstance(template_str, str):
        return str(template_str)

    length = len(template_str)

    def replace_match(match: re.Match) -> str:
        nonlocal length
        var_path = match.group(1)
        val = resolve_path(data, var_path)
        text = "" if val is None else str(val)
        length += len(text)
        # Checked while expanding: repeating {$} many times must not build a huge string.
        if length > MAX_INTERPOLATED_LENGTH:
            raise ValueError(f"Template result is longer than {MAX_INTERPOLATED_LENGTH} characters")
        return text

    return PLACEHOLDER.sub(replace_match, template_str)


class BaseNode(ABC):
    node_type: str

    @abstractmethod
    async def execute(
        self,
        input_data: dict[str, Any],
        config: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute the node logic and return the output dictionary."""
        raise NotImplementedError
