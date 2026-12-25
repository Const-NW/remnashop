from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import BaseSql
from app.core.db.timestamp import TimestampMixin


class AntifraudSettings(BaseSql, TimestampMixin):
    __tablename__ = "antifraud_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    notify_customer: Mapped[bool] = mapped_column(server_default="true")
    enabled: Mapped[bool] = mapped_column(server_default="false")
    action: Mapped[str] = mapped_column(String(24), server_default="OBSERVE")
    window_days: Mapped[int] = mapped_column(default=30, server_default="30")
    policy_since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    scan_offset: Mapped[int] = mapped_column(server_default="0")
