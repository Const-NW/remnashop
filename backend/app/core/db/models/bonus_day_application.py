from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import BaseSql
from app.core.db.timestamp import TimestampMixin
from app.core.enums import BonusDayApplicationStatus


class BonusDayApplication(BaseSql, TimestampMixin):
    """Days debited for an automatic extension: a repeated task finds its row
    and finishes it instead of debiting again."""

    __tablename__ = "bonus_day_applications"

    # also the renewal's idempotency key
    key: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), index=True
    )
    days: Mapped[int]
    status: Mapped[BonusDayApplicationStatus] = mapped_column(
        default=BonusDayApplicationStatus.PENDING
    )
