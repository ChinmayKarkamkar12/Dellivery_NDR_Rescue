"""opt-out per shipment instead of per phone"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("shipments", sa.Column("opted_out_at", sa.DateTime(timezone=True), nullable=True))
    # Only the parcels the customer actually said STOP on, not every parcel of that phone.
    op.execute(
        """
        UPDATE shipments AS s
        SET opted_out_at = c.at
        FROM (
            SELECT shipment_id, min(last_activity_at) AS at
            FROM conversations
            WHERE state = 'OPTED_OUT'
            GROUP BY shipment_id
        ) AS c
        WHERE c.shipment_id = s.id
        """
    )
    op.drop_table("opt_outs")


def downgrade() -> None:
    op.create_table(
        "opt_outs",
        sa.Column("tms_account_id", sa.BigInteger(), nullable=False),
        sa.Column("phone_hash", sa.String(length=64), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tms_account_id"], ["tms_accounts.id"], name=op.f("fk_opt_outs_tms_account_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_opt_outs")),
        sa.UniqueConstraint(
            "tms_account_id", "phone_hash", name=op.f("uq_opt_outs_tms_account_id_phone_hash")
        ),
    )
    op.execute(
        """
        INSERT INTO opt_outs (tms_account_id, phone_hash)
        SELECT DISTINCT tms_account_id, phone_hash FROM shipments WHERE opted_out_at IS NOT NULL
        """
    )
    op.drop_column("shipments", "opted_out_at")
