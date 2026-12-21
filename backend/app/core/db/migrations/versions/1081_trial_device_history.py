from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1081"
down_revision: Union[str, None] = "1080"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trial_device_history",
        sa.Column("digest", sa.LargeBinary(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("trial_id", sa.Integer(), nullable=False),
        sa.Column(
            "observed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("digest", "user_id"),
    )
    op.create_index("ix_trial_device_history_user_id", "trial_device_history", ["user_id"])


def downgrade() -> None:
    op.drop_table("trial_device_history")
