import asyncio
import uuid

from app.services.engine import runner


def test_stop_execution_stops_the_running_node(monkeypatch):
    effects = []

    class SlowExecutor:
        def __init__(self, execution_id):
            pass

        async def run_with_timeout(self, timeout):
            await asyncio.sleep(0.05)
            effects.append("side effect")

    monkeypatch.setattr(runner, "WorkflowExecutor", SlowExecutor)

    async def scenario():
        execution_id = uuid.uuid4()
        task = runner.launch_execution(execution_id)
        await asyncio.sleep(0)
        assert await runner.stop_execution(execution_id)
        assert task.cancelled()
        await asyncio.sleep(0.1)

    asyncio.run(scenario())
    assert effects == []
