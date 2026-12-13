import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from app.application.errors.exceptions import ConflictError, NotFoundError
from app.application.services.session_tasks import SessionTasks, finish_session
from app.domain.external.file_storage import FileStorage
from app.domain.external.json_parser import JSONParser
from app.domain.external.llm import LLM
from app.domain.external.sandbox import Sandbox
from app.domain.external.search import SearchEngine
from app.domain.models.app_config import A2AConfig, AgentConfig, MCPConfig
from app.domain.models.event import ErrorEvent, MessageEvent, TerminalEvent
from app.domain.models.session import Session, SessionStatus
from app.domain.repositories.uow import IUnitOfWork
from app.domain.services.agent_task_runner import AgentTaskRunner

logger = logging.getLogger(__name__)


class AgentService:
    def __init__(
            self,
            uow_factory: Callable[[], IUnitOfWork],
            llm: LLM,
            agent_config: AgentConfig,
            mcp_config: MCPConfig,
            a2a_config: A2AConfig,
            sandbox_cls: type[Sandbox],
            tasks: SessionTasks,
            json_parser: JSONParser,
            search_engine: SearchEngine,
            file_storage: FileStorage,
            memory_compactor: Any | None = None,
            episodic_memory_service: Any | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._llm = llm
        self._agent_config = agent_config
        self._mcp_config = mcp_config
        self._a2a_config = a2a_config
        self._sandbox_cls = sandbox_cls
        self._tasks = tasks
        self._json_parser = json_parser
        self._search_engine = search_engine
        self._file_storage = file_storage
        self._memory_compactor = memory_compactor
        self._episodic_memory_service = episodic_memory_service

    @staticmethod
    def _message_mentions_attachment(message: str) -> bool:
        message = message.lower()
        keywords = (
            "文件", "附件", "上传", "读取", "内容", "file", "attachment", "upload", "read",
            ".txt", ".md", ".csv", ".json", ".xlsx", ".pdf",
        )
        return any(keyword in message for keyword in keywords)

    async def submit(self, session_id: str, user_id: str, message: str, attachments: list[str]) -> None:
        async with self._tasks.lock(session_id):
            async with self._uow_factory() as uow:
                session = await uow.session.get_by_id(session_id, include_events=False)
                if not session or session.user_id != user_id:
                    raise NotFoundError("该会话不存在，请核实后重试")
                if self._tasks.has_task(session_id):
                    raise ConflictError("当前任务还在运行，请等待或停止后再发送。")

                if attachments:
                    files = [
                        file for file_id in attachments
                        if (file := await uow.file.get_by_id(file_id)) and file.user_id == user_id
                    ]
                elif self._message_mentions_attachment(message):
                    files = session.files
                else:
                    files = []

                event = MessageEvent(role="user", message=message, attachments=files)
                await uow.session.assign_task(session_id, str(uuid4()))
                await uow.session.add_event(session_id, event)
                await uow.session.update_latest_message(session_id, event.message, event.created_at)
                await uow.session.update_unread_message_count(session_id, 0)

            async def finish(result: TerminalEvent) -> None:
                async with self._uow_factory() as uow:
                    await finish_session(uow, session_id, result)

            self._tasks.start(session_id, self._execute(session, event), finish)

    async def _execute(self, session: Session, event: MessageEvent) -> TerminalEvent:
        sandbox = None
        task_deadline = asyncio.get_running_loop().time() + self._agent_config.task_timeout_seconds
        try:
            try:
                async with asyncio.timeout_at(min(
                        task_deadline, asyncio.get_running_loop().time() + self._agent_config.event_timeout_seconds,
                )):
                    if session.sandbox_id:
                        sandbox = await self._sandbox_cls.get(session.sandbox_id)
                    if not sandbox:
                        sandbox = await self._sandbox_cls.create()
                        async with self._uow_factory() as uow:
                            await uow.session.assign_sandbox(session.id, sandbox.id)
                    browser = await sandbox.get_browser()
            except TimeoutError:
                return ErrorEvent(error="准备沙箱超时，请检查本地沙箱服务后重试。")

            runner = AgentTaskRunner(
                uow_factory=self._uow_factory,
                llm=self._llm,
                agent_config=self._agent_config,
                mcp_config=self._mcp_config,
                a2a_config=self._a2a_config,
                session_id=session.id,
                file_storage=self._file_storage,
                json_parser=self._json_parser,
                browser=browser,
                search_engine=self._search_engine,
                sandbox=sandbox,
                memory_compactor=self._memory_compactor,
                episodic_memory_service=self._episodic_memory_service,
            )
            return await runner.invoke(event, session.status, task_deadline)
        finally:
            if sandbox:
                try:
                    async with asyncio.timeout(2):
                        await sandbox.disconnect()
                except Exception:
                    logger.warning("Could not close sandbox connection for %s", session.id, exc_info=True)
