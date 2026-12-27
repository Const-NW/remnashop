from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest
from redis.asyncio import Redis
from remnapy import RemnawaveSDK
from sqlalchemy import select, update

from app.core.db.models.bonus_day_application import BonusDayApplication
from app.core.db.models.event_outbox import EventOutboxEntry
from app.core.db.models.subscription import Subscription
from app.core.db.uow import UnitOfWork
from app.core.enums import BonusDayApplicationStatus, SubscriptionStatus
from app.core.error_codes import ErrorCode
from app.core.exceptions import (
    RemnawavePanelUnavailableError,
    RetryableTaskError,
    ValidationError,
)
from app.core.ports import EventPublisher
from app.modules.plans.dto import PlanDto, UpdatePlanDto
from app.modules.plans.repository import PlanRepository
from app.modules.referrals.bonus_application_repository import BonusDayApplicationRepository
from app.modules.referrals.bonus_targets import BonusDaysTargets
from app.modules.referrals.dto import ApplyBonusDaysDto
from app.modules.referrals.invite_repository import ReferralInviteRepository
from app.modules.referrals.usecases import (
    ApplyBonusDaysUseCase,
    PruneReferralInvitesUseCase,
    SweepBonusDayApplicationsUseCase,
)
from app.modules.subscriptions import PanelTrafficUsage
from app.modules.subscriptions.dto import SubscriptionDto
from app.modules.subscriptions.idempotency_repository import PurchaseIdempotencyRepository
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.usecases import PurchaseSubscriptionUseCase
from app.modules.users.dto import UserDto
from app.modules.users.repository import UserRepository
from tests.fakes.dispatch import RecordingDispatch
from tests.modules.referrals.test_redeem_bonus_days import (
    _bonus_days,
    _paid_subscription,
    _plan,
    _user_with_days,
)

_KEY = "auto-apply-key"


@pytest.fixture
def applications(user_repository: UserRepository) -> BonusDayApplicationRepository:
    return BonusDayApplicationRepository(user_repository.session)


@pytest.fixture
def apply(
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    applications: BonusDayApplicationRepository,
    plan_repository: PlanRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    idempotency_repository: PurchaseIdempotencyRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    remnawave_sdk: RemnawaveSDK,
    redis: Redis,
) -> ApplyBonusDaysUseCase:
    return ApplyBonusDaysUseCase(
        user_repository,
        subscription_repository,
        applications,
        BonusDaysTargets(plan_repository, PanelTrafficUsage(remnawave_sdk), uow),
        purchase_subscription_use_case,
        idempotency_repository,
        uow,
        event_publisher,
        redis,
    )


@pytest.fixture
async def customer(
    plan_repository: PlanRepository,
    user_repository: UserRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    uow: UnitOfWork,
) -> tuple[UserDto, PlanDto, SubscriptionDto]:
    """Balance of 10 days and one active paid subscription, committed: a failing
    renewal's rollback must not take the setup with it."""
    async with uow:
        plan = await _plan(plan_repository)
        user = await _user_with_days(user_repository, 941_001, 10)
    return user, plan, await _paid_subscription(purchase_subscription_use_case, plan, user)


def _dto(user: UserDto, *, days: int = 4, final_attempt: bool = False) -> ApplyBonusDaysDto:
    return ApplyBonusDaysDto(
        user_id=user.id, days=days, idempotency_key=_KEY, final_attempt=final_attempt
    )


async def _status(users: UserRepository) -> Optional[BonusDayApplicationStatus]:
    status: Optional[BonusDayApplicationStatus] = await users.session.scalar(
        select(BonusDayApplication.status).where(BonusDayApplication.key == _KEY)
    )
    return status


async def _events(users: UserRepository, event_type: str) -> int:
    rows = await users.session.scalars(
        select(EventOutboxEntry.id).where(EventOutboxEntry.event_type == event_type)
    )
    return len(rows.all())


async def _added_days(subscriptions: SubscriptionRepository, before: SubscriptionDto) -> float:
    after = await subscriptions.get_by_id(before.id)
    # the panel keeps milliseconds
    return round((after.expire_at - before.expire_at) / timedelta(days=1), 3)


def _fail_renewal(
    monkeypatch: pytest.MonkeyPatch, purchase: PurchaseSubscriptionUseCase, *errors: Exception
) -> None:
    """The panel write lands with its date pinned, then the local step fails."""
    lifecycle = purchase._renew._lifecycle_service
    real_renew = lifecycle.renew
    left = list(errors)

    async def _renew(subscription_id: int, expire_at: object, **credit: object) -> SubscriptionDto:
        if left:
            raise left.pop(0)
        return await real_renew(subscription_id, expire_at, **credit)

    monkeypatch.setattr(lifecycle, "renew", _renew)


def _fail_purchase(
    monkeypatch: pytest.MonkeyPatch, purchase: PurchaseSubscriptionUseCase, error: Exception
) -> None:
    """Nothing pinned, nothing on the panel."""

    async def _execute(actor: object, data: object) -> SubscriptionDto:
        raise error

    monkeypatch.setattr(purchase, "_execute", _execute)


async def test_applies_to_the_only_active_subscription(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
) -> None:
    user, _, subscription = customer

    await apply.system(_dto(user))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, user.id) == 6
    assert await _status(user_repository) is BonusDayApplicationStatus.DONE
    assert await _events(user_repository, "BonusDaysRedeemedEvent") == 1


@pytest.mark.parametrize(
    "case",
    [
        "none",
        "two",
        "trial",
        "unlimited",
        SubscriptionStatus.DISABLED,
        SubscriptionStatus.EXPIRED,
        SubscriptionStatus.LIMITED,
        "plan_refuses",
    ],
)
async def test_keeps_the_days_on_the_balance(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    plan_repository: PlanRepository,
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    case: str,
) -> None:
    user, plan, subscription = customer
    if case == "two":
        await _paid_subscription(purchase_subscription_use_case, plan, user)
    elif case == "plan_refuses":
        await plan_repository.update(UpdatePlanDto(plan_id=plan.id, allow_bonus_days=False))
    else:
        values: dict[str, object] = {
            "none": {"status": SubscriptionStatus.DELETED},
            "trial": {"is_trial": True},
            "unlimited": {"expire_at": subscription.expire_at.replace(year=2099)},
        }.get(case) or {"status": case}
        await user_repository.session.execute(
            update(Subscription).where(Subscription.id == subscription.id).values(**values)
        )
    before = await subscription_repository.get_by_id(subscription.id)

    await apply.system(_dto(user))

    assert await _added_days(subscription_repository, before) == 0
    assert await _bonus_days(user_repository, user.id) == 10
    assert await _status(user_repository) is None


async def test_does_nothing_when_the_balance_is_below_the_reward(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
) -> None:
    user, _, subscription = customer

    await apply.system(_dto(user, days=11))

    assert await _added_days(subscription_repository, subscription) == 0
    assert await _bonus_days(user_repository, user.id) == 10
    assert await _status(user_repository) is None


async def test_does_not_reset_traffic(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    remnawave_store: dict[int, dict[str, dict[str, int]]],
) -> None:
    user, _, subscription = customer
    traffic = remnawave_store[subscription.remnawave_user_id]["userTraffic"]
    traffic["usedTrafficBytes"] = 123

    await apply.system(_dto(user))

    panel_user = remnawave_store[subscription.remnawave_user_id]
    assert panel_user["userTraffic"]["usedTrafficBytes"] == 123


async def test_repeat_after_success_changes_nothing(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
) -> None:
    user, _, subscription = customer

    await apply.system(_dto(user))
    await apply.system(_dto(user))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, user.id) == 6
    assert await _events(user_repository, "BonusDaysRedeemedEvent") == 1


async def test_repeat_after_a_crash_past_the_debit_does_not_debit_again(
    apply: ApplyBonusDaysUseCase,
    applications: BonusDayApplicationRepository,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    uow: UnitOfWork,
) -> None:
    user, _, subscription = customer
    async with uow:
        await user_repository.credit_bonus_days(user.id, -4)
        await applications.create(
            key=_KEY, user_id=user.id, subscription_id=subscription.id, days=4
        )

    await apply.system(_dto(user))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, user.id) == 6
    assert await _status(user_repository) is BonusDayApplicationStatus.DONE


async def test_repeat_with_a_pinned_date_extends_once(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _, subscription = customer
    _fail_renewal(monkeypatch, purchase_subscription_use_case, RuntimeError("commit lost"))

    with pytest.raises(RetryableTaskError):
        await apply.system(_dto(user))
    await apply.system(_dto(user))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, user.id) == 6
    assert await _status(user_repository) is BonusDayApplicationStatus.DONE


@pytest.mark.parametrize(
    ("error", "final_attempt"),
    [
        (RuntimeError("panel 502"), True),
        # a refusal won't change on a repeat: no need to wait for the last one
        (ValidationError("disabled", code=ErrorCode.SUBSCRIPTION_DISABLED), False),
    ],
)
async def test_final_failure_returns_the_days_once(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    final_attempt: bool,
) -> None:
    user, _, _ = customer
    _fail_purchase(monkeypatch, purchase_subscription_use_case, error)

    for _ in range(2):
        await apply.system(_dto(user, final_attempt=final_attempt))

    assert await _bonus_days(user_repository, user.id) == 10
    assert await _status(user_repository) is BonusDayApplicationStatus.REFUNDED


@pytest.mark.parametrize("final_attempt", [False, True])
async def test_a_renewal_held_by_another_attempt_waits_without_a_refund(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    idempotency_repository: PurchaseIdempotencyRepository,
    uow: UnitOfWork,
    final_attempt: bool,
) -> None:
    user, _, _ = customer
    # a killed attempt's claim, not stale yet
    async with uow:
        assert await idempotency_repository.claim(_KEY, stale_after=timedelta(minutes=15))

    with pytest.raises(RetryableTaskError):
        await apply.system(_dto(user, final_attempt=final_attempt))

    assert await _bonus_days(user_repository, user.id) == 6
    assert await _status(user_repository) is BonusDayApplicationStatus.PENDING
    assert await _events(user_repository, "BonusDaysRenewalStuckEvent") == 0


async def test_a_database_failure_past_the_debit_is_retried(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    idempotency_repository: PurchaseIdempotencyRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _, subscription = customer

    async def _down(*args: object) -> None:
        raise OSError("database is restarting")

    with monkeypatch.context() as broken:
        _fail_purchase(broken, purchase_subscription_use_case, OSError("database is restarting"))
        broken.setattr(idempotency_repository, "find_subscription_id", _down)
        with pytest.raises(RetryableTaskError):
            await apply.system(_dto(user))
    await apply.system(_dto(user))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, user.id) == 6


async def test_waits_for_an_unfinished_application_to_the_same_subscription(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    remnawave_sdk: RemnawaveSDK,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _, subscription = customer
    second = ApplyBonusDaysDto(user_id=user.id, days=3, idempotency_key="second-reward")

    async def _refuse(*args: object, **kwargs: object) -> None:
        raise RuntimeError("panel 502")

    # the first pins its date, the panel never gets it
    with monkeypatch.context() as broken:
        broken.setattr(remnawave_sdk.users, "update_user", _refuse)
        with pytest.raises(RetryableTaskError):
            await apply.system(_dto(user))
    with pytest.raises(RetryableTaskError):
        await apply.system(second)
    assert await _bonus_days(user_repository, user.id) == 6

    await apply.system(_dto(user))
    await apply.system(second)

    assert await _added_days(subscription_repository, subscription) == 7
    assert await _bonus_days(user_repository, user.id) == 3


async def test_a_merge_during_the_attempt_refunds_the_new_owner(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    uow: UnitOfWork,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, _, _ = customer
    async with uow:
        owner = await _user_with_days(user_repository, 941_003, 1)

    async def _merged_meanwhile(actor: object, data: object) -> SubscriptionDto:
        async with uow:
            await user_repository.session.execute(
                update(BonusDayApplication)
                .where(BonusDayApplication.key == _KEY)
                .values(user_id=owner.id)
            )
        raise RuntimeError("panel 502")

    monkeypatch.setattr(purchase_subscription_use_case, "_execute", _merged_meanwhile)

    await apply.system(_dto(source, final_attempt=True))

    assert await _bonus_days(user_repository, owner.id) == 5
    assert await _bonus_days(user_repository, source.id) == 6


async def test_a_merge_during_the_attempt_is_retried(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _, _ = customer
    _fail_purchase(
        monkeypatch,
        purchase_subscription_use_case,
        ValidationError("not yours", code=ErrorCode.TARGET_SUBSCRIPTION_NOT_OWNED),
    )

    with pytest.raises(RetryableTaskError):
        await apply.system(_dto(user))

    assert await _status(user_repository) is BonusDayApplicationStatus.PENDING


async def test_an_unreadable_second_subscription_is_not_taken_for_none(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, plan, _ = customer
    second = await _paid_subscription(purchase_subscription_use_case, plan, user)
    await user_repository.session.execute(
        update(Subscription)
        .where(Subscription.id == second.id)
        .values(status=SubscriptionStatus.LIMITED)
    )

    async def _unreadable(target: object) -> None:
        return None

    monkeypatch.setattr(apply._targets._usage, "used_traffic", _unreadable)

    with pytest.raises(RemnawavePanelUnavailableError):
        await apply.system(_dto(user))

    assert await _bonus_days(user_repository, user.id) == 10


async def test_sweep_requeues_only_applications_left_unfinished(
    applications: BonusDayApplicationRepository,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    uow: UnitOfWork,
) -> None:
    user, _, subscription = customer
    now = datetime.now(timezone.utc)
    status = BonusDayApplicationStatus
    for key, state, age in (
        ("lost", status.PENDING, 31),
        ("retrying", status.PENDING, 5),
        ("stuck", status.STUCK, 31),
        ("done", status.DONE, 31),
    ):
        await applications.create(key=key, user_id=user.id, subscription_id=subscription.id, days=2)
        await user_repository.session.execute(
            update(BonusDayApplication)
            .where(BonusDayApplication.key == key)
            .values(status=state, updated_at=now - timedelta(minutes=age))
        )
    dispatch = RecordingDispatch()
    sweep = SweepBonusDayApplicationsUseCase(applications, uow, dispatch)

    # the second run finds it queued a moment ago
    for _ in range(2):
        await sweep.system()

    assert dispatch.messages == [{"user_id": user.id, "days": 2, "idempotency_key": "lost"}]


async def test_final_failure_with_a_pinned_date_flags_the_renewal(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _, _ = customer
    _fail_renewal(monkeypatch, purchase_subscription_use_case, RuntimeError("commit lost"))

    await apply.system(_dto(user, final_attempt=True))

    assert await _bonus_days(user_repository, user.id) == 6
    assert await _events(user_repository, "BonusDaysRenewalStuckEvent") == 1
    # an admin's to finish: nothing picks it up again
    assert await _status(user_repository) is BonusDayApplicationStatus.STUCK


async def test_a_failure_after_the_renewal_landed_does_not_refund(
    apply: ApplyBonusDaysUseCase,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    purchase_subscription_use_case: PurchaseSubscriptionUseCase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _, subscription = customer

    async def _push(*args: object, **kwargs: object) -> None:
        raise RuntimeError("panel 502")

    monkeypatch.setattr(purchase_subscription_use_case._renew, "_push_after_commit", _push)

    await apply.system(_dto(user, final_attempt=True))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, user.id) == 6
    assert await _status(user_repository) is BonusDayApplicationStatus.DONE


async def test_resumes_for_the_owner_after_an_account_merge(
    apply: ApplyBonusDaysUseCase,
    applications: BonusDayApplicationRepository,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    subscription_repository: SubscriptionRepository,
    uow: UnitOfWork,
) -> None:
    source, _, subscription = customer
    async with uow:
        owner = await _user_with_days(user_repository, 941_002, 6)
        await user_repository.credit_bonus_days(source.id, -10)
        await applications.create(
            key=_KEY, user_id=owner.id, subscription_id=subscription.id, days=4
        )
        await user_repository.session.execute(
            update(Subscription).where(Subscription.id == subscription.id).values(user_id=owner.id)
        )

    await apply.system(_dto(source))

    assert await _added_days(subscription_repository, subscription) == 4
    assert await _bonus_days(user_repository, owner.id) == 6
    assert await _bonus_days(user_repository, source.id) == 0


async def test_prune_drops_only_old_settled_applications(
    applications: BonusDayApplicationRepository,
    customer: tuple[UserDto, PlanDto, SubscriptionDto],
    user_repository: UserRepository,
    uow: UnitOfWork,
) -> None:
    user, _, subscription = customer
    now = datetime.now(timezone.utc)
    done, pending = BonusDayApplicationStatus.DONE, BonusDayApplicationStatus.PENDING
    for key, status, age in (
        ("old-done", done, 31),
        ("old-refunded", BonusDayApplicationStatus.REFUNDED, 31),
        ("old-pending", pending, 31),
        ("recent-done", done, 29),
    ):
        await applications.create(key=key, user_id=user.id, subscription_id=subscription.id, days=1)
        await user_repository.session.execute(
            update(BonusDayApplication)
            .where(BonusDayApplication.key == key)
            .values(status=status, updated_at=now - timedelta(days=age))
        )

    await PruneReferralInvitesUseCase(
        ReferralInviteRepository(user_repository.session), applications, uow
    ).system()

    left = set(await user_repository.session.scalars(select(BonusDayApplication.key)))
    assert left == {"old-pending", "recent-done"}
