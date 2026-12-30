from datetime import datetime, timedelta, tzinfo
from typing import Final, Optional

from sqlalchemy import ColumnElement, and_, exists, false, or_, select
from sqlalchemy.orm import aliased

from app.core.constants import TIMEZONE
from app.core.db.filters import expired_subscription
from app.core.db.models.ad_link_attribution import AdLinkAttribution
from app.core.db.models.referral import Referral
from app.core.db.models.subscription import Subscription
from app.core.db.models.transaction import Transaction
from app.core.db.models.user import User
from app.core.enums import SubscriptionStatus, TransactionStatus
from app.core.utils.time import range_end_utc, range_start_utc
from app.modules.audience.dto import AudienceFiltersDto, AudienceSubscriptionFilter

_LIVE: Final[tuple[SubscriptionStatus, ...]] = (
    SubscriptionStatus.ACTIVE,
    SubscriptionStatus.LIMITED,
)


def _has_subscription(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
    return exists(select(Subscription.id).where(Subscription.user_id == User.id, *conditions))


# its own alias: it's asked from inside a test of another subscription row,
# and the plain table would correlate to that row instead of to the user
_OtherSubscription: Final[type[Subscription]] = aliased(Subscription)


# live and expired as `SubscriptionDto.customer_status`: a lost expiry webhook leaves
# the row live past its date
def _live(now: datetime, table: type[Subscription] = Subscription) -> ColumnElement[bool]:
    return and_(table.status.in_(_LIVE), table.expire_at > now)


def _expired(now: datetime) -> ColumnElement[bool]:
    return or_(
        expired_subscription(),
        and_(Subscription.status.in_(_LIVE), Subscription.expire_at <= now),
    )


def _has_live(now: datetime) -> ColumnElement[bool]:
    return exists(
        select(_OtherSubscription.id)
        .where(_OtherSubscription.user_id == User.id, _live(now, _OtherSubscription))
        .correlate(User)
    )


def _bucket_row(bucket: AudienceSubscriptionFilter, now: datetime) -> Optional[ColumnElement[bool]]:
    """The bucket as a test of one subscription; None for NONE, which has none."""
    if bucket is AudienceSubscriptionFilter.ACTIVE:
        return and_(_live(now), Subscription.is_trial.is_(False))
    if bucket is AudienceSubscriptionFilter.TRIAL:
        return and_(_live(now), Subscription.is_trial.is_(True))
    if bucket is AudienceSubscriptionFilter.EXPIRED:
        return and_(_expired(now), ~_has_live(now))
    if bucket is AudienceSubscriptionFilter.LIMITED:
        return and_(_live(now), Subscription.status == SubscriptionStatus.LIMITED)
    return None


_PAID: Final[ColumnElement[bool]] = exists(
    select(Transaction.id).where(
        Transaction.user_id == User.id,
        Transaction.status == TransactionStatus.PAID,
        Transaction.is_test.is_(False),
    )
)
_REFERRED: Final[ColumnElement[bool]] = exists(
    select(Referral.id).where(Referral.referred_id == User.id)
)


def _flag(condition: ColumnElement[bool], wanted: bool) -> ColumnElement[bool]:
    return condition if wanted else ~condition


def _subscription_conditions(
    audience: AudienceFiltersDto, now: datetime
) -> list[ColumnElement[bool]]:
    # every filter tests the same subscription: an expiring trial next to a paid
    # subscription good for months doesn't make its owner "paid, expiring"
    row_filters: list[ColumnElement[bool]] = []
    if audience.plan_ids:
        row_filters.append(
            Subscription.plan_snapshot["plan_id"].as_integer().in_(audience.plan_ids)
        )
        # another filter that names the status decides it: the plan of an expired one counts
        if not audience.subscription and audience.expired_within_days is None:
            row_filters.append(_live(now))
    if audience.expires_within_days is not None:
        row_filters.append(
            and_(
                _live(now),
                Subscription.expire_at < now + timedelta(days=audience.expires_within_days),
            )
        )
    if audience.expired_within_days is not None:
        row_filters.append(
            and_(
                _expired(now),
                Subscription.expire_at >= now - timedelta(days=audience.expired_within_days),
                Subscription.expire_at < now,
                ~_has_live(now),
            )
        )
    if audience.not_connected_within_days is not None:
        row_filters.append(
            and_(
                _live(now),
                Subscription.first_connected_at.is_(None),
                Subscription.created_at >= now - timedelta(days=audience.not_connected_within_days),
            )
        )
    buckets = audience.subscription or []
    bucket_rows = [row for row in (_bucket_row(b, now) for b in buckets) if row is not None]
    parts: list[ColumnElement[bool]] = []
    if bucket_rows or (row_filters and not buckets):
        if bucket_rows:
            row_filters.insert(0, or_(*bucket_rows))
        parts.append(_has_subscription(and_(*row_filters)))
    if AudienceSubscriptionFilter.NONE in buckets and not row_filters:
        parts.append(~_has_subscription(Subscription.status != SubscriptionStatus.DELETED))
    if not parts:
        # only NONE with a subscription filter: no one has both
        return [false()] if buckets or row_filters else []
    return [or_(*parts)]


def _profile_conditions(audience: AudienceFiltersDto, zone: tzinfo) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if audience.paid is not None:
        conditions.append(_flag(_PAID, audience.paid))
    if audience.locales:
        conditions.append(User.language.in_(audience.locales))
    # picked dates are the shop's days
    registered_from = range_start_utc(audience.registered_from, zone)
    registered_to = range_end_utc(audience.registered_to, zone)
    if registered_from is not None:
        conditions.append(User.created_at >= registered_from)
    if registered_to is not None:
        conditions.append(User.created_at < registered_to)
    if audience.ad_link_ids:
        conditions.append(
            exists(
                select(AdLinkAttribution.id).where(
                    AdLinkAttribution.user_id == User.id,
                    AdLinkAttribution.ad_link_id.in_(audience.ad_link_ids),
                )
            )
        )
    if audience.referred is not None:
        conditions.append(_flag(_REFERRED, audience.referred))
    if audience.has_telegram is not None:
        conditions.append(_flag(User.telegram_id.is_not(None), audience.has_telegram))
    if audience.has_email is not None:
        conditions.append(_flag(User.email.is_not(None), audience.has_email))
    return conditions


def audience_conditions(
    audience: AudienceFiltersDto, now: datetime, zone: tzinfo = TIMEZONE
) -> list[ColumnElement[bool]]:
    """Tests of a `users` row, all of which must hold; none for an empty filter set."""
    return _subscription_conditions(audience, now) + _profile_conditions(audience, zone)
