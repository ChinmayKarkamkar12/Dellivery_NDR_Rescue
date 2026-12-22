"""at most one reminder per conversation, enforced in the database"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A second reminder_sent event for one conversation fails, whatever the code does.
    op.execute(
        "CREATE UNIQUE INDEX uq_timeline_events_one_reminder ON timeline_events (conversation_id) "
        "WHERE type = 'reminder_sent'"
    )


def downgrade() -> None:
    op.drop_index("uq_timeline_events_one_reminder", table_name="timeline_events")
