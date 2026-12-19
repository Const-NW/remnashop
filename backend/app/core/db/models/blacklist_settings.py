from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import BaseSql
from app.core.db.timestamp import TimestampMixin
from app.core.enums import BlacklistSubscriptionAction


class BlacklistSettings(BaseSql, TimestampMixin):
    __tablename__ = "blacklist_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    # what happens to the live subscriptions of a customer the blacklist blocks
    subscription_action: Mapped[BlacklistSubscriptionAction] = mapped_column(
        default=BlacklistSubscriptionAction.NONE, server_default="NONE"
    )
    trial_device_block_enabled: Mapped[bool] = mapped_column(default=False, server_default="false")
    trial_device_action: Mapped[BlacklistSubscriptionAction] = mapped_column(
        default=BlacklistSubscriptionAction.NONE, server_default="NONE"
    )
