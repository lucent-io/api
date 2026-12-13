import pytest
from sqlalchemy import func, select

from app.domain.models.event import MessageEvent, TitleEvent
from app.domain.models.session import Session
from app.infrastructure.models import MessageModel, SessionEventModel
from app.infrastructure.storage.postgres import get_postgres, get_uow


@pytest.mark.asyncio
async def test_messages_and_execution_events_use_separate_tables() -> None:
    postgres = get_postgres()
    await postgres.init()
    session = Session(user_id="timeline-storage-test", title="timeline storage test")
    message = MessageEvent(role="user", message="hello")
    title = TitleEvent(title="new title")

    try:
        async with get_uow() as uow:
            await uow.session.save(session)
            await uow.session.add_event(session.id, message)
            await uow.session.add_event(session.id, title)

        async with postgres.session_factory() as db_session:
            message_count = await db_session.scalar(
                select(func.count()).select_from(MessageModel).where(
                    MessageModel.session_id == session.id
                )
            )
            event_count = await db_session.scalar(
                select(func.count()).select_from(SessionEventModel).where(
                    SessionEventModel.session_id == session.id
                )
            )
        assert message_count == 1
        assert event_count == 1

        async with get_uow() as uow:
            restored = await uow.session.get_by_id(session.id)
        assert restored is not None
        assert [event.id for event in restored.events] == [message.id, title.id]
        assert restored.events[0].type == "message"
        assert restored.events[1].type == "title"
        assert [event.sequence for event in restored.events] == [1, 2]

        async with get_uow() as uow:
            assert await uow.session.get_timeline(session.id, "not-the-owner", 0) is None
            status, newer = await uow.session.get_timeline(session.id, session.user_id, 1)
            assert status == session.status
            assert [event.id for event in newer] == [title.id]

        async with get_uow() as uow:
            await uow.session.delete_by_id(session.id)

        async with postgres.session_factory() as db_session:
            remaining_messages = await db_session.scalar(
                select(func.count()).select_from(MessageModel).where(
                    MessageModel.session_id == session.id
                )
            )
            remaining_events = await db_session.scalar(
                select(func.count()).select_from(SessionEventModel).where(
                    SessionEventModel.session_id == session.id
                )
            )
        assert remaining_messages == 0
        assert remaining_events == 0
    finally:
        async with get_uow() as uow:
            await uow.session.delete_by_id(session.id)
        await postgres.shutdown()
