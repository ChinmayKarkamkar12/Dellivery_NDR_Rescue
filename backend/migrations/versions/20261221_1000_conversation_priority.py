"""conversation priority"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("priority", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        "ix_conversations_to_contact",
        "conversations",
        [sa.text("priority DESC"), "ndr_event_id"],
        unique=False,
        postgresql_where=sa.text("state = 'NEW'"),
    )


def downgrade() -> None:
    op.drop_index("ix_conversations_to_contact", table_name="conversations")
    op.drop_column("conversations", "priority")
