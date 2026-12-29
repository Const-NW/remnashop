from datetime import datetime, tzinfo
from typing import Optional

from sqlalchemy import ColumnElement, and_

from app.core.constants import TIMEZONE
from app.core.db.filters import in_ids
from app.core.db.models.user import User
from app.core.enums import (
    BroadcastCategory,
    BroadcastChannel,
    BroadcastDelivery,
    BroadcastRecipientStatus,
)
from app.modules.audience import audience_conditions
from app.modules.broadcasts.channels import sends_telegram
from app.modules.broadcasts.dto import BroadcastAudienceDto, BroadcastRecipientError


def deliverable_email() -> ColumnElement[bool]:
    return and_(User.email.is_not(None), User.email_undeliverable_at.is_(None))


def _bot_reachable() -> ColumnElement[bool]:
    return and_(User.telegram_id.is_not(None), User.is_bot_blocked.is_(False))


def channel_condition(
    channel: BroadcastChannel, delivery: BroadcastDelivery, email_fallback: bool
) -> Optional[ColumnElement[bool]]:
    # None: the delivery mode never sends on this channel. A customer who blocked the bot is no
    # Telegram recipient (counted or materialized); the fallback email reaches them like one
    # without Telegram, as customer notifications do.
    if channel is BroadcastChannel.TELEGRAM:
        return _bot_reachable() if sends_telegram(delivery) else None
    if delivery is BroadcastDelivery.TELEGRAM:
        return and_(~_bot_reachable(), deliverable_email()) if email_fallback else None
    return deliverable_email()


def audience_predicate(
    audience: BroadcastAudienceDto,
    category: BroadcastCategory,
    now: datetime,
    zone: tzinfo = TIMEZONE,
) -> ColumnElement[bool]:
    conditions: list[ColumnElement[bool]] = [
        User.deleted_at.is_(None),
        User.is_blocked.is_(False),
    ]
    if category is BroadcastCategory.MARKETING:
        conditions.append(User.marketing_opt_out.is_(False))

    if audience.user_ids:
        return and_(*conditions, in_ids(User.id, audience.user_ids))

    return and_(*conditions, *audience_conditions(audience, now, zone))


_Drop = tuple[BroadcastRecipientStatus, ColumnElement[bool], BroadcastRecipientError]


def send_time_drops(channel: BroadcastChannel, marketing: bool) -> list[_Drop]:
    """Why a pending recipient no longer gets the message, first match first: the
    audience was built at materialization, a block or opt-out since then still wins."""
    canceled = BroadcastRecipientStatus.CANCELED
    failed = BroadcastRecipientStatus.FAILED
    drops: list[_Drop] = [(canceled, User.is_blocked.is_(True), BroadcastRecipientError.BLOCKED)]
    if marketing:
        drops.append(
            (canceled, User.marketing_opt_out.is_(True), BroadcastRecipientError.OPTED_OUT)
        )
    if channel is BroadcastChannel.TELEGRAM:
        # a user who lost their telegram_id since materialization can never be reached
        drops.append((failed, User.telegram_id.is_(None), BroadcastRecipientError.NO_TELEGRAM))
        drops.append(
            (
                BroadcastRecipientStatus.BLOCKED,
                User.is_bot_blocked.is_(True),
                BroadcastRecipientError.BOT_BLOCKED,
            )
        )
    else:
        drops.append((failed, User.email.is_(None), BroadcastRecipientError.NO_EMAIL))
        drops.append(
            (
                failed,
                User.email_undeliverable_at.is_not(None),
                BroadcastRecipientError.UNDELIVERABLE,
            )
        )
    return drops
