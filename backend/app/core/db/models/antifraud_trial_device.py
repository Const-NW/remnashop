from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import BaseSql


class AntifraudTrialDevice(BaseSql):
    __tablename__ = "antifraud_trial_devices"
    __table_args__ = (
        Index(
            "ix_antifraud_trial_devices_history", "fingerprint", "first_seen_at", "subscription_id"
        ),
    )

    subscription_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    reviewed_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
