"""split messages and session events

Revision ID: c6f47a2d19ab
Revises: 91d3a8f42b10
Create Date: 2026-11-15 10:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "c6f47a2d19ab"
down_revision: Union[str, Sequence[str], None] = "91d3a8f42b10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("next_sequence", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )

    op.create_table(
        "messages",
        sa.Column("id", sa.String(length=255), nullable=False),
        sa.Column("event_id", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), server_default=sa.text("''::text"), nullable=False),
        sa.Column(
            "content_type",
            sa.String(length=32),
            server_default=sa.text("'text'::character varying"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'completed'::character varying"),
            nullable=False,
        ),
        sa.Column("reply_to_id", sa.String(length=255), nullable=True),
        sa.Column(
            "attachments",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP(0)"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP(0)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["reply_to_id"], ["messages.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_messages_id"),
        sa.UniqueConstraint("session_id", "event_id", name="uq_messages_session_event_id"),
        sa.UniqueConstraint("session_id", "sequence", name="uq_messages_session_sequence"),
    )
    op.create_index("ix_messages_session_id", "messages", ["session_id"])
    op.create_index("ix_messages_user_id", "messages", ["user_id"])

    op.create_table(
        "session_events",
        sa.Column("id", sa.String(length=255), nullable=False),
        sa.Column("event_id", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("task_id", sa.String(length=255), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP(0)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_session_events_id"),
        sa.UniqueConstraint("session_id", "event_id", name="uq_session_events_session_event_id"),
        sa.UniqueConstraint("session_id", "sequence", name="uq_session_events_session_sequence"),
    )
    op.create_index("ix_session_events_session_id", "session_events", ["session_id"])
    op.create_index("ix_session_events_task_id", "session_events", ["task_id"])
    op.create_index("ix_session_events_event_type", "session_events", ["event_type"])

    # Preserve the position of every legacy item so messages and execution
    # events can be merged into the exact same timeline after the split.
    op.execute(sa.text("""
        INSERT INTO messages (
            id, event_id, session_id, user_id, role, content, content_type, status,
            attachments, metadata, sequence, updated_at, created_at
        )
        SELECT
            md5('message:' || item.session_id || ':' || item.sequence),
            COALESCE(item.event->>'id', item.session_id || '-message-' || item.sequence),
            item.session_id,
            CASE WHEN item.event->>'role' = 'user' THEN item.user_id ELSE NULL END,
            COALESCE(item.event->>'role', 'assistant'),
            COALESCE(item.event->>'message', ''),
            'text',
            'completed',
            COALESCE(item.event->'attachments', '[]'::jsonb),
            '{}'::jsonb,
            item.sequence,
            item.created_at,
            item.created_at
        FROM (
            SELECT
                s.id AS session_id,
                s.user_id,
                legacy.event,
                legacy.sequence::integer AS sequence,
                COALESCE(
                    NULLIF(legacy.event->>'created_at', '')::timestamp,
                    s.created_at
                ) AS created_at
            FROM sessions AS s
            CROSS JOIN LATERAL jsonb_array_elements(s.events)
                WITH ORDINALITY AS legacy(event, sequence)
            WHERE legacy.event->>'type' = 'message'
        ) AS item
    """))

    op.execute(sa.text("""
        INSERT INTO session_events (
            id, event_id, session_id, task_id, sequence, event_type, payload, created_at
        )
        SELECT
            md5('event:' || item.session_id || ':' || item.sequence),
            COALESCE(item.event->>'id', item.session_id || '-event-' || item.sequence),
            item.session_id,
            item.task_id,
            item.sequence,
            item.event->>'type',
            item.event - 'id' - 'type' - 'created_at',
            item.created_at
        FROM (
            SELECT
                s.id AS session_id,
                s.task_id,
                legacy.event,
                legacy.sequence::integer AS sequence,
                COALESCE(
                    NULLIF(legacy.event->>'created_at', '')::timestamp,
                    s.created_at
                ) AS created_at
            FROM sessions AS s
            CROSS JOIN LATERAL jsonb_array_elements(s.events)
                WITH ORDINALITY AS legacy(event, sequence)
            WHERE legacy.event->>'type' IS NOT NULL
              AND legacy.event->>'type' <> 'message'
        ) AS item
    """))

    op.execute(sa.text("""
        UPDATE sessions
        SET next_sequence = jsonb_array_length(COALESCE(events, '[]'::jsonb))
    """))
    op.drop_column("sessions", "events")


def downgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column(
            "events",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.execute(sa.text("""
        UPDATE sessions AS s
        SET events = COALESCE(timeline.events, '[]'::jsonb)
        FROM (
            SELECT
                session_id,
                jsonb_agg(event ORDER BY sequence) AS events
            FROM (
                SELECT
                    session_id,
                    sequence,
                    jsonb_build_object(
                        'id', event_id,
                        'type', 'message',
                        'created_at', created_at,
                        'role', role,
                        'message', content,
                        'attachments', attachments
                    ) AS event
                FROM messages
                UNION ALL
                SELECT
                    session_id,
                    sequence,
                    payload || jsonb_build_object(
                        'id', event_id,
                        'type', event_type,
                        'created_at', created_at
                    ) AS event
                FROM session_events
            ) AS combined
            GROUP BY session_id
        ) AS timeline
        WHERE timeline.session_id = s.id
    """))

    op.drop_table("session_events")
    op.drop_table("messages")
    op.drop_column("sessions", "next_sequence")
