import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domain.models.app_config import AgentConfig
from app.domain.models.event import DoneEvent, ErrorEvent, MessageEvent, ToolEvent, WaitEvent
from app.domain.models.session import SessionStatus
from app.domain.services.agent_task_runner import AgentTaskRunner


async def hang(*args):
    await asyncio.Future()


def create_runner(flow, timeout=0.1):
    runner = object.__new__(AgentTaskRunner)
    runner._flow = SimpleNamespace(invoke=flow)
    runner._agent_config = AgentConfig(event_timeout_seconds=timeout)
    runner._sandbox = SimpleNamespace(ensure_sandbox=AsyncMock())
    runner._browser = SimpleNamespace(disconnect=AsyncMock())
    runner._mcp_tool = SimpleNamespace(initialize=AsyncMock(), cleanup=AsyncMock())
    runner._a2a_tool = SimpleNamespace(initialize=AsyncMock(), manager=None)
    runner._mcp_config = runner._a2a_config = None
    runner._record_progress = AsyncMock()
    runner._handle_tool_event = AsyncMock()
    return runner


async def run(runner, previous_status=SessionStatus.PENDING, deadline=1):
    return await runner.invoke(
        MessageEvent(role="user", message="test"),
        previous_status,
        asyncio.get_running_loop().time() + deadline,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["sandbox", "flow", "preview"])
async def test_task_times_out_when_progress_stalls(stage):
    closed = asyncio.Event()

    async def flow(message, *, resume):
        try:
            if stage == "flow":
                await hang()
            yield ToolEvent(tool_call_id="1", tool_name="browser", function_name="browser_navigate", function_args={})
            yield DoneEvent()
        finally:
            closed.set()

    runner = create_runner(flow)
    if stage == "sandbox":
        runner._sandbox.ensure_sandbox = hang
    if stage == "preview":
        runner._handle_tool_event = hang

    result = await run(runner)
    assert isinstance(result, ErrorEvent)
    assert "没有新进度" in result.error
    assert closed.is_set() == (stage != "sandbox")
    runner._browser.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_task_deadline_applies_even_with_regular_progress():
    async def flow(message, *, resume):
        while True:
            await asyncio.sleep(0.01)
            yield ToolEvent(tool_call_id="1", tool_name="browser", function_name="browser_navigate", function_args={})

    runner = create_runner(flow, timeout=0.2)
    result = await run(runner, deadline=0.06)
    assert isinstance(result, ErrorEvent)
    assert "任务执行超过" in result.error
    assert runner._record_progress.await_count >= 1


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", [WaitEvent(), DoneEvent(), ErrorEvent(error="test")])
async def test_terminal_event_ends_flow_and_resume_is_forwarded(terminal):
    async def flow(message, *, resume):
        assert resume
        yield terminal
        pytest.fail("flow continued after terminal event")

    runner = create_runner(flow)
    assert await run(runner, previous_status=SessionStatus.WAITING) is terminal
    runner._record_progress.assert_not_awaited()
