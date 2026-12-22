"""llm call attempts"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Defaults only fill rows that already exist; new rows always set both columns.
    op.add_column(
        "llm_calls",
        sa.Column(
            "request_id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
    )
    op.add_column(
        "llm_calls",
        sa.Column("attempt", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
    )
    op.alter_column("llm_calls", "request_id", server_default=None)
    op.alter_column("llm_calls", "attempt", server_default=None)
    op.create_index(op.f("ix_llm_calls_request_id"), "llm_calls", ["request_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_llm_calls_request_id"), table_name="llm_calls")
    op.drop_column("llm_calls", "attempt")
    op.drop_column("llm_calls", "request_id")
