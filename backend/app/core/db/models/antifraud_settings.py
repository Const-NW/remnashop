from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import BaseSql
from app.core.db.timestamp import TimestampMixin


class AntifraudSettings(BaseSql, TimestampMixin):
    __tablename__ = "antifraud_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    notify_customer: Mapped[bool] = mapped_column(server_default="true")
    enabled: Mapped[bool] = mapped_column(server_default="false")
    action: Mapped[str] = mapped_column(String(24), server_default="OBSERVE")
    scan_offset: Mapped[int] = mapped_column(server_default="0")
