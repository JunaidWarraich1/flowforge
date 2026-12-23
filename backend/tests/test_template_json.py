import json

import pytest

from app.services.engine.nodes.base import interpolate_template

DATA = {"name": "Ali", "count": 3, "items": [{"id": 7}]}


@pytest.mark.parametrize(
    "body", ['{"a": 1}', '{"o": {"b": 2}}', "{}", '[{"a": "x"}]', '{\n  "query": "value"\n}']
)
def test_json_without_placeholders_is_unchanged(body):
    assert interpolate_template(body, DATA) == body


def test_placeholders_inside_json_are_filled():
    body = '{"user": "{$.name}", "n": {count}, "first": {"id": { $.items.0.id }}}'

    result = json.loads(interpolate_template(body, DATA))

    assert result == {"user": "Ali", "n": 3, "first": {"id": 7}}
