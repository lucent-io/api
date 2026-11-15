import asyncio

import pytest

from app.domain.models.app_config import AgentConfig
from app.domain.models.message import Message
from app.domain.services.agent_task_runner import AgentTaskRunner


class HangingFlow:
    async def invoke(self, message):
        await asyncio.sleep(60)
        if False:
            yield None


@pytest.mark.asyncio
async def test_run_flow_stops_when_no_progress_event_is_emitted():
    runner = object.__new__(AgentTaskRunner)
    runner._flow = HangingFlow()
    runner._agent_config = AgentConfig(event_timeout_seconds=0.01)

    with pytest.raises(RuntimeError, match="没有产生新进度"):
        await anext(runner._run_flow(Message(message="test")))
