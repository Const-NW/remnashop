from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1092"
down_revision: Union[str, None] = "1091"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "antifraud_incidents",
        sa.Column("release_hold_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("antifraud_incidents", "release_hold_at")
