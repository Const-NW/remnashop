from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1086"
down_revision: Union[str, None] = "1085"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "antifraud_trial_devices",
        sa.Column("subscription_id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("reviewed_until", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint(
            "subscription_id", "fingerprint", name=op.f("pk_antifraud_trial_devices")
        ),
    )
    op.create_index(
        "ix_antifraud_trial_devices_history",
        "antifraud_trial_devices",
        ["fingerprint", "first_seen_at", "subscription_id"],
        unique=False,
    )
    # ### end Alembic commands ###


def downgrade() -> None:
    op.drop_table("antifraud_trial_devices")
