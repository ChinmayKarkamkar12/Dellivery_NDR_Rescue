"""conversation draft"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What the customer has told us so far, encrypted: it can hold an address.
    op.add_column("conversations", sa.Column("draft_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "draft_encrypted")
