from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "1085"
down_revision: Union[str, None] = "1084"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("trial_device_matches", postgresql.JSONB(), nullable=True))
    op.add_column("users", sa.Column("trial_device_block_id", sa.Integer(), nullable=True))
    op.add_column(
        "users",
        sa.Column("trial_device_exempt", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "blacklist_settings",
        sa.Column(
            "trial_device_block_enabled", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column(
        "blacklist_settings",
        sa.Column(
            "trial_device_action",
            sa.Enum(
                "NONE",
                "DISABLE",
                "DELETE",
                "PAUSE",
                name="trialdeviceaction",
                native_enum=False,
                length=16,
            ),
            server_default="NONE",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "trial_device_matches")
    op.drop_column("users", "trial_device_exempt")
    op.drop_column("users", "trial_device_block_id")
    op.drop_column("blacklist_settings", "trial_device_action")
    op.drop_column("blacklist_settings", "trial_device_block_enabled")
