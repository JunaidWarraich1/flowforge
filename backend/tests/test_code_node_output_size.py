import pytest

from app.services.engine.nodes.code import MAX_OUTPUT_SIZE, CodeNode


@pytest.mark.asyncio
async def test_shared_reference_doubling_is_rejected():
    # Tiny in memory, but 2**40 items when written out as JSON.
    code = "a = [0]\nfor i in range(40):\n    a = [a, a]\nresult = a"
    with pytest.raises(ValueError, match="too large"):
        await CodeNode().execute({}, {"code": code})


@pytest.mark.asyncio
async def test_repeated_reference_to_one_big_list_is_rejected():
    code = "row = [0] * 100000\nresult = [row] * 100000"
    with pytest.raises(ValueError, match="too large"):
        await CodeNode().execute({}, {"code": code})


@pytest.mark.asyncio
async def test_repeated_reference_to_one_long_string_is_rejected():
    code = "text = 'a' * 100000\nresult = [text] * 100000"
    with pytest.raises(ValueError, match="too large"):
        await CodeNode().execute({}, {"code": code})


@pytest.mark.asyncio
async def test_self_referencing_list_is_rejected():
    code = "a = []\na.append(a)\nresult = a"
    with pytest.raises(ValueError, match="too large"):
        await CodeNode().execute({}, {"code": code})


@pytest.mark.asyncio
async def test_normal_result_below_the_limit_is_returned():
    out = await CodeNode().execute({}, {"code": "result = [i * 2 for i in range(1000)]"})
    assert len(out["result"]) == 1000
    assert MAX_OUTPUT_SIZE > 10_000
