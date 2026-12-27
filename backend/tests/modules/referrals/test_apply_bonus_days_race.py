import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

import pytest
from redis.asyncio import Redis
from remnapy import RemnawaveSDK
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import AppConfig
from app.core.db.models import Plan, Subscription, User
from app.core.db.uow import UnitOfWork
from app.core.exceptions import RetryableTaskError, ValidationError
from app.modules.plans.repository import PlanRepository
from app.modules.pricing.repository import PricingRepository
from app.modules.referrals.bonus_application_repository import BonusDayApplicationRepository
from app.modules.referrals.bonus_targets import BonusDaysTargets
from app.modules.referrals.dto import ApplyBonusDaysDto, RedeemBonusDaysDto
from app.modules.referrals.usecases import ApplyBonusDaysUseCase, RedeemBonusDaysUseCase
from app.modules.settings.repository import SettingsRepository
from app.modules.subscriptions import PanelTrafficUsage
from app.modules.subscriptions.credit_segment_repository import CreditSegmentRepository
from app.modules.subscriptions.dto import SubscriptionDto
from app.modules.subscriptions.idempotency_repository import PurchaseIdempotencyRepository
from app.modules.subscriptions.lifecycle import SubscriptionLifecycleService
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.usecases import PurchaseSubscriptionUseCase
from app.modules.subscriptions.usecases.purchase_subscription.renew import RenewPurchase
from app.modules.users.dto import UserDto
from app.modules.users.repository import UserRepository
from tests.fakes.dispatch import RecordingDispatch
from tests.fakes.events import RecordingEventPublisher
from tests.fakes.recurring import make_recurring_lifecycle
from tests.modules.referrals.test_redeem_bonus_days import (
    _paid_subscription,
    _plan,
    _user_with_days,
)
from tests.modules.subscriptions.factories import make_eligibility

_TELEGRAM_ID: Final[int] = 942_001


@dataclass(frozen=True)
class _Worker:
    """One process's usecases over its own connection."""

    users: UserRepository
    subscriptions: SubscriptionRepository
    plans: PlanRepository
    purchase: PurchaseSubscriptionUseCase
    apply: ApplyBonusDaysUseCase
    redeem: RedeemBonusDaysUseCase
    uow: UnitOfWork


def _worker(session: AsyncSession, sdk: RemnawaveSDK, redis: Redis) -> _Worker:
    uow = UnitOfWork(session)
    events = RecordingEventPublisher()
    users = UserRepository(session)
    subscriptions = SubscriptionRepository(session)
    plans = PlanRepository(session)
    idempotency = PurchaseIdempotencyRepository(session)
    targets = BonusDaysTargets(plans, PanelTrafficUsage(sdk), uow)
    purchase = PurchaseSubscriptionUseCase(
        subscriptions,
        make_eligibility(session),
        sdk,
        uow,
        events,
        SubscriptionLifecycleService(subscriptions, CreditSegmentRepository(session)),
        PricingRepository(session),
        idempotency,
        users,
        AppConfig.get(),
        SettingsRepository(session),
        recurring_closer=make_recurring_lifecycle(session),
    )
    return _Worker(
        users=users,
        subscriptions=subscriptions,
        plans=plans,
        purchase=purchase,
        apply=ApplyBonusDaysUseCase(
            users,
            subscriptions,
            BonusDayApplicationRepository(session),
            targets,
            purchase,
            idempotency,
            uow,
            events,
            redis,
        ),
        redeem=RedeemBonusDaysUseCase(
            users, subscriptions, targets, purchase, idempotency, uow, events, RecordingDispatch()
        ),
        uow=uow,
    )


@pytest.fixture
async def workers(
    engine: AsyncEngine, remnawave_sdk: RemnawaveSDK, redis: Redis
) -> AsyncIterator[tuple[_Worker, _Worker]]:
    # separate connections, so the rows are committed for real and removed by hand
    try:
        async with engine.connect() as first, engine.connect() as second:
            sessions = [
                AsyncSession(bind=connection, expire_on_commit=False)
                for connection in (first, second)
            ]
            yield (
                _worker(sessions[0], remnawave_sdk, redis),
                _worker(sessions[1], remnawave_sdk, redis),
            )
            for session in sessions:
                await session.close()
    finally:
        async with engine.begin() as cleanup:
            buyer = select(User.id).where(User.telegram_id == _TELEGRAM_ID)
            await cleanup.execute(delete(Subscription).where(Subscription.user_id.in_(buyer)))
            await cleanup.execute(delete(User).where(User.telegram_id == _TELEGRAM_ID))
            await cleanup.execute(delete(Plan).where(Plan.public_code == "bonus-days"))


async def _customer(worker: _Worker, days: int) -> tuple[UserDto, SubscriptionDto]:
    async with worker.uow:
        plan = await _plan(worker.plans)
        user = await _user_with_days(worker.users, _TELEGRAM_ID, days)
    return user, await _paid_subscription(worker.purchase, plan, user)


async def _apply_until_done(worker: _Worker, user: UserDto, days: int, key: str) -> None:
    # the broker's retries, without their delay
    for _ in range(100):
        try:
            await worker.apply.system(
                ApplyBonusDaysDto(user_id=user.id, days=days, idempotency_key=key)
            )
            return
        except RetryableTaskError:
            await asyncio.sleep(0.02)
    raise AssertionError("never got the lock")


async def _outcome(worker: _Worker, user: UserDto, before: SubscriptionDto) -> tuple[float, int]:
    async with worker.uow:
        after = await worker.subscriptions.get_by_id(before.id)
        customer = await worker.users.find_by_id(user.id)
    assert customer is not None
    return round((after.expire_at - before.expire_at) / timedelta(days=1), 3), customer.bonus_days


async def test_two_rewards_at_once_both_extend(
    workers: tuple[_Worker, _Worker], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = workers
    user, subscription = await _customer(first, days=10)
    # wide enough for the other renewal to read the same panel date
    real_base = RenewPurchase._renewal_base

    async def _slow_base(renewal: RenewPurchase, target: SubscriptionDto) -> datetime:
        base = await real_base(renewal, target)
        await asyncio.sleep(0.2)
        return base

    monkeypatch.setattr(RenewPurchase, "_renewal_base", _slow_base)

    await asyncio.gather(
        _apply_until_done(first, user, 4, "race-1"), _apply_until_done(second, user, 3, "race-2")
    )

    assert await _outcome(first, user, subscription) == (7, 3)


async def test_redeem_and_auto_apply_share_the_balance(workers: tuple[_Worker, _Worker]) -> None:
    first, second = workers
    user, subscription = await _customer(first, days=4)

    async def _redeem() -> None:
        try:
            await first.redeem(user, RedeemBonusDaysDto(subscription_id=subscription.id, days=4))
        except ValidationError:
            pass  # the automatic one spent the balance first

    await asyncio.gather(_redeem(), _apply_until_done(second, user, 4, "race-3"))

    assert await _outcome(first, user, subscription) == (4, 0)
