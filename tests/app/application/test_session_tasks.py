import asyncio

import pytest

from app.application.services.session_tasks import SessionTasks
from app.domain.models.event import StoppedEvent


@pytest.mark.asyncio
async def test_immediate_stop_persists_terminal_event_even_before_execution_starts():
    tasks = SessionTasks()
    terminal = []

    async def execute():
        pytest.fail("This task must be cancelled before it enters execution")

    async def finish(event):
        terminal.append(event)

    tasks.start("test", execute(), finish)
    assert await tasks.stop("test")
    assert not await tasks.stop("test")
    assert len(terminal) == 1
    assert isinstance(terminal[0], StoppedEvent)


@pytest.mark.asyncio
async def test_concurrent_stop_requests_wait_for_same_final_write():
    tasks = SessionTasks()
    running = asyncio.Event()
    terminal = []

    async def execute():
        running.set()
        await asyncio.Future()

    async def finish(event):
        await asyncio.sleep(0)
        terminal.append(event)

    tasks.start("test", execute(), finish)
    await running.wait()
    await asyncio.gather(tasks.stop("test"), tasks.stop("test"))
    assert len(terminal) == 1
    assert isinstance(terminal[0], StoppedEvent)
