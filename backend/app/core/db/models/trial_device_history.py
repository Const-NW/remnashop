from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import BaseSql


class TrialDeviceHistory(BaseSql):
    """A first observation belongs to the account, not the lifetime of a panel user."""

    __tablename__ = "trial_device_history"

    digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # Historical reference only. A subscription may be removed.
    trial_id: Mapped[int]
    observed_at: Mapped[datetime] = mapped_column(server_default=func.now())
