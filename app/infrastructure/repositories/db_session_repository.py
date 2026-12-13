import logging
from datetime import datetime
from typing import List, Optional

from pydantic import TypeAdapter
from sqlalchemy import select, delete, update, func, cast
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.event import BaseEvent, Event, MessageEvent
from app.domain.models.file import File
from app.domain.models.memory import Memory
from app.domain.models.session import Session, SessionStatus
from app.domain.repositories.session_repository import SessionRepository
from app.infrastructure.models import MessageModel, SessionEventModel, SessionModel

logger = logging.getLogger(__name__)
event_adapter = TypeAdapter(Event)


class DBSessionRepository(SessionRepository):
    """基于Postgres数据库的会话仓库"""

    def __init__(self, db_session: AsyncSession) -> None:
        """构造函数，完成数据仓库的初始化"""
        self.db_session = db_session

    async def save(self, session: Session) -> None:
        """根据传递的领域模型更新或者新增会话"""
        # 1.根据id查询会话是否存在
        stmt = select(SessionModel).where(SessionModel.id == session.id)
        result = await self.db_session.execute(stmt)
        record = result.scalar_one_or_none()

        # 2.如果会话不存在则新建会话
        if not record:
            record = SessionModel.from_domain(session)
            self.db_session.add(record)
            await self.db_session.flush()
            for event in session.events:
                await self.add_event(session.id, event)
            return

        # 3.会话存在则更新会话
        record.update_from_domain(session)

    async def get_all(self, user_id: Optional[str] = None) -> List[Session]:
        """获取所有会话列表"""
        # 1.构建sql查询所有记录
        stmt = select(SessionModel).order_by(SessionModel.latest_message_at.desc())
        if user_id:
            stmt = (
                select(SessionModel)
                .where(SessionModel.user_id == user_id)
                .order_by(SessionModel.latest_message_at.desc())
            )
        result = await self.db_session.execute(stmt)
        records = result.scalars().all()

        # 2.将数据循环遍历成Session
        return [record.to_domain() for record in records]

    async def get_by_id(self, session_id: str, *, include_events: bool = True) -> Optional[Session]:
        """根据id查询会话"""
        # 1.根据id查询会话是否存在
        stmt = select(SessionModel).where(SessionModel.id == session_id)
        result = await self.db_session.execute(stmt)
        record = result.scalar_one_or_none()

        # 2.判断会话记录是否存在并返回
        if record is None:
            return None

        session = record.to_domain()
        if include_events:
            session.events = await self._get_events(session_id, 0, record.next_sequence)
        return session

    async def get_timeline(
            self, session_id: str, user_id: str, after: int,
    ) -> Optional[tuple[SessionStatus, List[Event]]]:
        stmt = select(SessionModel.status, SessionModel.next_sequence).where(
            SessionModel.id == session_id, SessionModel.user_id == user_id,
        )
        row = (await self.db_session.execute(stmt)).one_or_none()
        if row is None:
            return None
        status, through = row
        # The status and upper boundary come from one snapshot, even if a write commits mid-read.
        events = await self._get_events(session_id, after, through) if after < through else []
        return SessionStatus(status), events

    async def _get_events(self, session_id: str, after: int, through: int) -> List[Event]:
        """Load messages and execution events, then rebuild the original timeline."""
        message_result = await self.db_session.execute(
            select(MessageModel)
            .where(MessageModel.session_id == session_id, MessageModel.sequence > after, MessageModel.sequence <= through)
            .order_by(MessageModel.sequence)
        )
        event_result = await self.db_session.execute(
            select(SessionEventModel)
            .where(SessionEventModel.session_id == session_id, SessionEventModel.sequence > after, SessionEventModel.sequence <= through)
            .order_by(SessionEventModel.sequence)
        )

        serialized_events = []
        for message in message_result.scalars().all():
            serialized_events.append((
                message.sequence,
                {
                    "id": message.event_id,
                    "type": "message",
                    "created_at": message.created_at,
                    "role": message.role,
                    "message": message.content,
                    "attachments": message.attachments,
                },
            ))
        for event in event_result.scalars().all():
            serialized_events.append((
                event.sequence,
                {
                    "id": event.event_id,
                    "type": event.event_type,
                    "created_at": event.created_at,
                    **event.payload,
                },
            ))

        serialized_events.sort(key=lambda item: item[0])
        return [event_adapter.validate_python({**data, "sequence": sequence}) for sequence, data in serialized_events]

    async def assign_task(self, session_id: str, task_id: str) -> None:
        await self.db_session.execute(
            update(SessionModel).where(SessionModel.id == session_id)
            .values(task_id=task_id, status=SessionStatus.RUNNING.value)
        )

    async def assign_sandbox(self, session_id: str, sandbox_id: str) -> None:
        await self.db_session.execute(
            update(SessionModel).where(SessionModel.id == session_id).values(sandbox_id=sandbox_id)
        )

    async def get_running_ids(self) -> List[str]:
        rows = await self.db_session.scalars(
            select(SessionModel.id).where(SessionModel.status == SessionStatus.RUNNING.value)
        )
        return list(rows)

    async def delete_by_id(self, session_id: str) -> None:
        """根据传递的id删除会话"""
        # 1.构建删除语句
        stmt = delete(SessionModel).where(SessionModel.id == session_id)

        # 2.执行sql无需检查是否删除
        await self.db_session.execute(stmt)

    async def update_title(self, session_id: str, title: str) -> None:
        """更新会话标题"""
        # 1.构建更新语句并执行
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(title=title)
        )
        result = await self.db_session.execute(stmt)

        # 2.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def update_latest_message(self, session_id: str, message: str, timestamp: datetime) -> None:
        """更新会话最新消息"""
        # 1.构建更新语句并执行
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(
                latest_message=message,
                latest_message_at=timestamp,
            )
        )
        result = await self.db_session.execute(stmt)

        # 2.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def add_event(self, session_id: str, event: BaseEvent) -> None:
        """Persist a visible message or a task execution event."""
        # A single counter preserves the original order across both tables.
        sequence_stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(
                next_sequence=SessionModel.next_sequence + 1,
            )
            .returning(SessionModel.next_sequence, SessionModel.user_id, SessionModel.task_id)
        )
        result = await self.db_session.execute(sequence_stmt)
        sequence_row = result.one_or_none()

        if sequence_row is None:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

        sequence, user_id, task_id = sequence_row
        if isinstance(event, MessageEvent):
            self.db_session.add(MessageModel(
                event_id=event.id,
                session_id=session_id,
                user_id=user_id if event.role == "user" else None,
                role=event.role,
                content=event.message,
                content_type="text",
                status="completed",
                attachments=[attachment.model_dump(mode="json") for attachment in event.attachments],
                metadata_={},
                sequence=sequence,
                created_at=event.created_at,
            ))
            return

        self.db_session.add(SessionEventModel(
            event_id=event.id,
            session_id=session_id,
            task_id=task_id,
            sequence=sequence,
            event_type=event.type,
            payload=event.model_dump(mode="json", exclude={"id", "type", "created_at"}),
            created_at=event.created_at,
        ))

    async def add_file(self, session_id: str, file: File) -> None:
        """往会话中新增文件"""
        # 1.将file序列化为json
        file_data = file.model_dump(mode="json")

        # 2.构建原子更新语句并执行
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(
                files=func.coalesce(SessionModel.files, cast([], JSONB)) + cast([file_data], JSONB),
            )
        )
        result = await self.db_session.execute(stmt)

        # 3.检查是否新增成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def remove_file(self, session_id: str, file_id: str) -> None:
        """移除会话中的指定文件"""
        # 1.查询会话记录并加锁
        stmt = select(SessionModel).where(SessionModel.id == session_id).with_for_update()
        result = await self.db_session.execute(stmt)
        record = result.scalar_one_or_none()

        # 2.检查会话记录是否存在
        if not record:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

        # 3.会话记录存在在，则在内存中过滤files
        if not record.files:
            return
        original_length = len(record.files)
        new_files = [file for file in record.files if file.get("id") != file_id]

        # 4.判断文件长度是否有变化
        if len(new_files) == original_length:
            return

        # 5.更新数据
        record.files = new_files

    async def get_file_by_path(self, session_id: str, filepath: str) -> Optional[File]:
        """根据文件路径获取文件信息"""
        # 1.构建语句查询文件列表
        stmt = select(SessionModel.files).where(SessionModel.id == session_id)
        result = await self.db_session.execute(stmt)
        files = result.scalar_one_or_none()

        # 2.判断是否为空，如果不存在则返回None
        if not files:
            return None

        # 3.遍历查找数据，如果最后没找到则返回空
        for file in files:
            if file.get("filepath", "") == filepath:
                return File(**file)

        return None

    async def update_status(self, session_id: str, status: SessionStatus) -> None:
        """更新会话状态"""
        # 1.构建更新语句并执行
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(status=status.value)
        )
        result = await self.db_session.execute(stmt)

        # 2.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def update_unread_message_count(self, session_id: str, count: int) -> None:
        """更新会话的未读消息数"""
        # 1.构建更新语句并执行
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(unread_message_count=count)
        )
        result = await self.db_session.execute(stmt)

        # 2.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def increment_unread_message_count(self, session_id: str) -> None:
        """新增会话的未读消息数"""
        # 1.构建新增未读消息数语句并更新
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(
                unread_message_count=func.coalesce(SessionModel.unread_message_count, 0) + 1,
            )
        )
        result = await self.db_session.execute(stmt)

        # 2.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def decrement_unread_message_count(self, session_id: str) -> None:
        """将会话中的未读消息数-1"""
        # 1.构建新增未读消息数语句并更新
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(
                # 2.核心逻辑：GREATEST((当前值-1), 0)避免出现负数
                unread_message_count=func.greatest(
                    func.coalesce(SessionModel.unread_message_count, 0) - 1,
                    0
                )
            )
        )
        result = await self.db_session.execute(stmt)

        # 3.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def save_memory(self, session_id: str, agent_name: str, memory: Memory) -> None:
        """存储或者更新会话中的记忆(字典直接覆盖)

        存储格式 {"system_messages": [...], "working_messages": [...]}（episodic 瞬态不持久化）
        """
        # 1.将memory序列化为持久化结构（只含 system + working）
        memory_data = memory.to_dict()

        # 2.构建要打补丁的字典
        patch_data = {agent_name: memory_data}

        # 3.执行合并更新
        stmt = (
            update(SessionModel)
            .where(SessionModel.id == session_id)
            .values(
                memories=func.coalesce(SessionModel.memories, cast({}, JSONB)) + cast(patch_data, JSONB),
            )
        )
        result = await self.db_session.execute(stmt)

        # 4.检查是否更新成功
        if result.rowcount == 0:
            raise ValueError(f"会话[{session_id}]不存在，请核实后重试")

    async def get_memory(self, session_id: str, agent_name: str) -> Memory:
        """获取指定会话的agent记忆信息

        通过 Memory.from_dict 兼容三种历史格式（messages / system_messages+working / 新格式）。
        """
        # 1.查询会话记忆信息
        stmt = (
            select(SessionModel.memories[agent_name])
            .where(SessionModel.id == session_id)
        )
        result = await self.db_session.execute(stmt)
        memory_data = result.scalar_one_or_none()

        # 2.存在则构建（自动兼容旧格式迁移），不存在则返回空记忆
        if memory_data:
            return Memory.from_dict(memory_data)

        return Memory()
