import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any
from weakref import WeakValueDictionary

from app.domain.models.event import DoneEvent, ErrorEvent, StoppedEvent, TerminalEvent, WaitEvent
from app.domain.models.session import SessionStatus
from app.domain.repositories.uow import IUnitOfWork

logger = logging.getLogger(__name__)


async def finish_session(uow: IUnitOfWork, session_id: str, event: TerminalEvent) -> None:
    status = {
        DoneEvent: SessionStatus.COMPLETED,
        ErrorEvent: SessionStatus.FAILED,
        StoppedEvent: SessionStatus.STOPPED,
        WaitEvent: SessionStatus.WAITING,
    }[type(event)]
    await uow.session.update_status(session_id, status)
    await uow.session.add_event(session_id, event)


@dataclass
class ActiveTask:
    execution: asyncio.Task[TerminalEvent]
    completion: asyncio.Task[None]


class SessionTasks:
    """Own the single in-process worker for each session."""

    def __init__(self) -> None:
        self._active: dict[str, ActiveTask] = {}
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def lock(self, session_id: str) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    def has_task(self, session_id: str) -> bool:
        return session_id in self._active

    def start(
            self,
            session_id: str,
            run: Coroutine[Any, Any, TerminalEvent],
            finish: Callable[[TerminalEvent], Awaitable[None]],
    ) -> None:
        execution = asyncio.create_task(run, name=f"faber-execute:{session_id}")

        async def complete() -> None:
            # Stopping can cancel execution even before the worker starts, but never its final write.
            try:
                try:
                    event = await execution
                except asyncio.CancelledError:
                    event = StoppedEvent()
                except Exception:
                    logger.exception("Session %s failed", session_id)
                    event = ErrorEvent(error="任务执行失败，请检查服务日志后重试。")
                await finish(event)
            finally:
                self._active.pop(session_id, None)

        completion = asyncio.create_task(complete(), name=f"faber-finish:{session_id}")
        self._active[session_id] = ActiveTask(execution, completion)

        def report_failure(task: asyncio.Task[None]) -> None:
            if not task.cancelled() and (error := task.exception()):
                logger.error("Could not finalize session %s", session_id, exc_info=error)

        completion.add_done_callback(report_failure)

    async def stop(self, session_id: str) -> bool:
        active = self._active.get(session_id)
        if active is None:
            return False
        if not active.execution.cancelling():
            active.execution.cancel()
        await asyncio.shield(active.completion)
        return True

    async def shutdown(self) -> None:
        await asyncio.gather(*(self.stop(session_id) for session_id in tuple(self._active)), return_exceptions=True)


session_tasks = SessionTasks()
