"""brand settings the console can edit, and the log of changes to them"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("brands", sa.Column("display_name", sa.Text(), nullable=True))
    op.add_column("brands", sa.Column("reminder_delay_s", sa.Integer(), nullable=True))
    op.add_column(
        "brands",
        sa.Column("max_reattempt_days", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.create_table(
        "brand_config_changes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("brand_id", sa.BigInteger(), nullable=False),
        sa.Column("changed_by", sa.Text(), nullable=False),
        sa.Column("before", JSONB(), nullable=False),
        sa.Column("after", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["brand_id"], ["brands.id"], name="fk_brand_config_changes_brand_id_brands"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_brand_config_changes"),
    )
    op.create_index("ix_brand_config_changes_brand_id", "brand_config_changes", ["brand_id"])


def downgrade() -> None:
    op.drop_table("brand_config_changes")
    op.drop_column("brands", "max_reattempt_days")
    op.drop_column("brands", "reminder_delay_s")
    op.drop_column("brands", "display_name")
