from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1087"
down_revision: Union[str, None] = "1086"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "bonus_day_applications",
        sa.Column("key", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("subscription_id", sa.Integer(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PENDING", "DONE", "REFUNDED", "STUCK", name="bonusdayapplicationstatus"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("fk_bonus_day_applications_subscription_id_subscriptions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_bonus_day_applications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_bonus_day_applications")),
    )
    op.create_index(
        op.f("ix_bonus_day_applications_subscription_id"),
        "bonus_day_applications",
        ["subscription_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_bonus_day_applications_user_id"),
        "bonus_day_applications",
        ["user_id"],
        unique=False,
    )
    op.add_column(
        "referral_settings",
        sa.Column("auto_apply_bonus_days", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("referral_settings", "auto_apply_bonus_days")
    op.drop_index(op.f("ix_bonus_day_applications_user_id"), table_name="bonus_day_applications")
    op.drop_index(
        op.f("ix_bonus_day_applications_subscription_id"), table_name="bonus_day_applications"
    )
    op.drop_table("bonus_day_applications")
    sa.Enum(name="bonusdayapplicationstatus").drop(op.get_bind())
    # ### end Alembic commands ###
