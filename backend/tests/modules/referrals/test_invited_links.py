from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.core.db.uow import UnitOfWork
from app.core.enums import (
    Currency,
    DiscountSource,
    PaymentGatewayType,
    PurchaseChannel,
    PurchaseType,
    ReferralRewardType,
    Role,
    SubscriptionStatus,
    TransactionStatus,
)
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.ports import EventPublisher
from app.core.utils.time import datetime_now
from app.modules.referrals.dto import (
    AttachInvitedUserDto,
    DetachInvitedUserDto,
    InvitedUserLinkDto,
    UpdateReferralSettingsDto,
)
from app.modules.referrals.repository import ReferralRepository
from app.modules.referrals.usecases.attach_invited_user import AttachInvitedUserUseCase
from app.modules.referrals.usecases.detach_invited_user import DetachInvitedUserUseCase
from app.modules.referrals.usecases.preview_attach_invited_user import (
    PreviewAttachInvitedUserUseCase,
)
from app.modules.referrals.usecases.preview_detach_invited_user import (
    PreviewDetachInvitedUserUseCase,
)
from app.modules.subscriptions.dto import CreateSubscriptionDto
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.transactions.dto import CreateTransactionDto
from app.modules.transactions.repository import TransactionRepository
from app.modules.users.dto import CreateUserDto, UserDto
from app.modules.users.repository import UserRepository
from tests.modules.subscriptions.factories import make_plan_snapshot


@pytest.fixture
async def owner(user_repository: UserRepository) -> UserDto:
    return await user_repository.create(CreateUserDto(name="links-owner", role=Role.OWNER))


@dataclass
class _RecordingDispatch:
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def kiq(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


@pytest.fixture
def dispatch() -> _RecordingDispatch:
    return _RecordingDispatch()


@pytest.fixture
def apply_dispatch() -> _RecordingDispatch:
    return _RecordingDispatch()


@pytest.fixture
def attach(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    transaction_repository: TransactionRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    dispatch: _RecordingDispatch,
    apply_dispatch: _RecordingDispatch,
) -> AttachInvitedUserUseCase:
    return AttachInvitedUserUseCase(
        referral_repository,
        user_repository,
        transaction_repository,
        uow,
        event_publisher,
        dispatch,
        apply_dispatch,
    )


@pytest.fixture
def detach(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
) -> DetachInvitedUserUseCase:
    return DetachInvitedUserUseCase(referral_repository, user_repository, uow, event_publisher)


async def _user(user_repository: UserRepository, telegram_id: int) -> int:
    return (await user_repository.create(CreateUserDto(name="u", telegram_id=telegram_id))).id


async def test_attach_creates_the_link_and_rewards_the_invitee_on_request(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    attach: AttachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    await referral_repository.update_settings(
        UpdateReferralSettingsDto(enabled=True, invitee_reward_amount=5)
    )
    referrer = await _user(user_repository, 7001)
    invitee = await _user(user_repository, 7002)

    await attach(
        owner,
        AttachInvitedUserDto(
            referrer_id=referrer,
            referred_id=invitee,
            reassign=False,
            reward_invitee=True,
            reward_past_payments=False,
        ),
    )

    edge = await referral_repository.find_by_referred_id(invitee)
    assert edge is not None and edge.referrer_id == referrer
    assert (await user_repository.find_by_id(invitee)).bonus_days == 5


async def test_attach_schedules_auto_apply_of_the_invitee_reward(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    attach: AttachInvitedUserUseCase,
    apply_dispatch: _RecordingDispatch,
    owner: UserDto,
) -> None:
    await referral_repository.update_settings(
        UpdateReferralSettingsDto(enabled=True, invitee_reward_amount=5, auto_apply_bonus_days=True)
    )
    referrer = await _user(user_repository, 7003)
    invitee = await _user(user_repository, 7004)

    await attach(
        owner,
        AttachInvitedUserDto(
            referrer_id=referrer,
            referred_id=invitee,
            reassign=False,
            reward_invitee=True,
            reward_past_payments=False,
        ),
    )

    [call] = apply_dispatch.calls
    assert (call["user_id"], call["days"]) == (invitee, 5)


async def test_attach_moves_a_link_only_with_reassign(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    attach: AttachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    first = await _user(user_repository, 7011)
    second = await _user(user_repository, 7012)
    invitee = await _user(user_repository, 7013)
    await referral_repository.create_referral(referrer_id=first, referred_id=invitee, level=1)
    await attach(
        owner,
        AttachInvitedUserDto(
            referrer_id=second,
            referred_id=invitee,
            reassign=True,
            reward_invitee=False,
            reward_past_payments=False,
        ),
    )
    edge = await referral_repository.find_by_referred_id(invitee)
    assert edge is not None and edge.referrer_id == second

    # an error rolls the test's transaction back, so it goes last
    with pytest.raises(ConflictError) as error:
        await attach(
            owner,
            AttachInvitedUserDto(
                referrer_id=first,
                referred_id=invitee,
                reassign=False,
                reward_invitee=False,
                reward_past_payments=False,
            ),
        )
    assert error.value.code is ErrorCode.REFERRER_ALREADY_SET


@pytest.mark.parametrize("to_self", [False, True])
async def test_attach_refuses_a_cycle_and_self(
    to_self: bool,
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    attach: AttachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    parent = await _user(user_repository, 7021)
    child = await _user(user_repository, 7022)
    await referral_repository.create_referral(referrer_id=parent, referred_id=child, level=1)

    referrer = parent if to_self else child
    with pytest.raises(ValidationError) as error:
        await attach(
            owner,
            AttachInvitedUserDto(
                referrer_id=referrer,
                referred_id=parent,
                reassign=True,
                reward_invitee=False,
                reward_past_payments=False,
            ),
        )
    assert error.value.code is ErrorCode.REFERRAL_CYCLE


async def test_attach_preview_names_the_current_referrer(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    owner: UserDto,
) -> None:
    first = await _user(user_repository, 7031)
    second = await _user(user_repository, 7032)
    invitee = await _user(user_repository, 7033)
    await referral_repository.create_referral(referrer_id=first, referred_id=invitee, level=1)

    preview = await PreviewAttachInvitedUserUseCase(
        referral_repository,
        user_repository,
        TransactionRepository(referral_repository.session),
        uow,
    )(owner, InvitedUserLinkDto(referrer_id=second, referred_id=invitee))

    assert preview.has_referrer
    assert preview.current_referrer is not None and preview.current_referrer.id == first
    assert preview.invitee_reward_amount == 0  # program off


async def test_detach_reverses_rewards_only_on_request(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    detach: DetachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    referrer = await _user(user_repository, 7041)
    invitee = await _user(user_repository, 7042)
    other = await _user(user_repository, 7043)
    edge = await referral_repository.create_referral(
        referrer_id=referrer, referred_id=invitee, level=1
    )
    await referral_repository.create_reward(
        referral_id=edge.id,
        referrer_id=referrer,
        subscription_id=None,  # type: ignore[arg-type]
        payment_key="pay-detach",
        type=ReferralRewardType.POINTS,
        amount=Decimal(40),
    )
    await user_repository.credit_points(referrer, Decimal(40))

    preview = await PreviewDetachInvitedUserUseCase(referral_repository, user_repository, uow)(
        owner, InvitedUserLinkDto(referrer_id=referrer, referred_id=invitee)
    )
    assert preview.points == Decimal(40) and preview.bonus_days == 0

    await detach(
        owner,
        DetachInvitedUserDto(referrer_id=referrer, referred_id=invitee, reverse_rewards=True),
    )

    assert await referral_repository.find_by_referred_id(invitee) is None
    assert (await user_repository.find_by_id(referrer)).points == Decimal(0)

    with pytest.raises(NotFoundError):
        await detach(
            owner,
            DetachInvitedUserDto(referrer_id=other, referred_id=invitee, reverse_rewards=True),
        )


async def test_detach_keeps_rewards_by_default(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    detach: DetachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    referrer = await _user(user_repository, 7051)
    invitee = await _user(user_repository, 7052)
    edge = await referral_repository.create_referral(
        referrer_id=referrer, referred_id=invitee, level=1
    )
    await referral_repository.create_reward(
        referral_id=edge.id,
        referrer_id=referrer,
        subscription_id=None,  # type: ignore[arg-type]
        payment_key="pay-keep",
        type=ReferralRewardType.EXTRA_DAYS,
        amount=Decimal(10),
    )
    await user_repository.credit_bonus_days(referrer, 10)

    await detach(
        owner,
        DetachInvitedUserDto(referrer_id=referrer, referred_id=invitee, reverse_rewards=False),
    )

    assert (await user_repository.find_by_id(referrer)).bonus_days == 10


def _attach_dto(referrer_id: int, referred_id: int, **flags: bool) -> AttachInvitedUserDto:
    return AttachInvitedUserDto(
        referrer_id=referrer_id,
        referred_id=referred_id,
        reassign=flags.get("reassign", False),
        reward_invitee=False,
        reward_past_payments=flags.get("reward_past_payments", False),
    )


async def _levels(referral_repository: ReferralRepository, *user_ids: int) -> list[int]:
    levels = []
    for user_id in user_ids:
        edge = await referral_repository.find_by_referred_id(user_id)
        assert edge is not None
        levels.append(edge.level)
    return levels


async def test_attach_and_detach_relevel_the_users_own_invitees(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    attach: AttachInvitedUserUseCase,
    detach: DetachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    await referral_repository.update_settings(UpdateReferralSettingsDto(max_level=3))
    top = await _user(user_repository, 7061)
    middle = await _user(user_repository, 7062)
    child = await _user(user_repository, 7063)
    grandchild = await _user(user_repository, 7064)
    await referral_repository.create_referral(referrer_id=middle, referred_id=child, level=1)
    await referral_repository.create_referral(referrer_id=child, referred_id=grandchild, level=2)

    await attach(owner, _attach_dto(top, middle))
    assert await _levels(referral_repository, middle, child, grandchild) == [1, 2, 3]

    await detach(
        owner, DetachInvitedUserDto(referrer_id=top, referred_id=middle, reverse_rewards=False)
    )
    assert await _levels(referral_repository, child, grandchild) == [1, 2]


async def test_attach_queues_rewards_for_past_paid_orders_only_on_request(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    transaction_repository: TransactionRepository,
    subscription_repository: SubscriptionRepository,
    uow: UnitOfWork,
    attach: AttachInvitedUserUseCase,
    dispatch: _RecordingDispatch,
    owner: UserDto,
) -> None:
    await referral_repository.update_settings(UpdateReferralSettingsDto(enabled=True))
    referrer = await _user(user_repository, 7071)
    invitee = await _user(user_repository, 7072)
    other = await _user(user_repository, 7073)
    subscription = await subscription_repository.create(
        CreateSubscriptionDto(
            user_id=invitee,
            remnawave_user_id=7072,
            status=SubscriptionStatus.ACTIVE,
            traffic_limit=0,
            device_limit=0,
            expire_at=datetime_now(),
            url="https://example.test/sub",
            plan_snapshot=make_plan_snapshot(plan_id=1),
        )
    )
    for key, price, status, issued in (
        ("past-paid", Decimal("500"), TransactionStatus.PAID, True),
        ("past-unissued", Decimal("500"), TransactionStatus.PAID, False),
        ("past-free", Decimal("0"), TransactionStatus.PAID, True),
        ("past-refunded", Decimal("500"), TransactionStatus.REFUNDED, True),
    ):
        async with uow:
            order = await transaction_repository.create(
                _renewal_order(invitee, key, price, subscription.id)
            )
        await transaction_repository.mark_status(order.id, status)
        if issued:
            await transaction_repository.mark_fulfilled(order.id, subscription.id)

    await attach(owner, _attach_dto(referrer, other))
    assert dispatch.calls == []

    await attach(owner, _attach_dto(referrer, invitee, reward_past_payments=True))
    assert [call["payment_key"] for call in dispatch.calls] == ["past-paid"]
    assert dispatch.calls[0]["is_new_purchase"] is False


def _renewal_order(
    user_id: int, key: str, price: Decimal, subscription_id: int
) -> CreateTransactionDto:
    return CreateTransactionDto(
        channel=PurchaseChannel.CABINET,
        user_id=user_id,
        plan_id=None,
        plan_snapshot=make_plan_snapshot(plan_id=1),
        duration_days=30,
        currency=Currency.RUB,
        purchase_type=PurchaseType.RENEW,
        target_subscription_id=subscription_id,
        gateway_type=PaymentGatewayType.YOOKASSA,
        base_price=price,
        discount_percent=0,
        discount_source=DiscountSource.NONE,
        final_price=price,
        anchor_base_price=price,
        anchor_final_price=price,
        customer_email=None,
        idempotency_key=key,
        expires_at=datetime_now() + timedelta(minutes=30),
    )


async def test_attach_refuses_a_cycle_deeper_than_the_reward_levels(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    attach: AttachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    await referral_repository.update_settings(UpdateReferralSettingsDto(max_level=2))
    a, b, c, d = [await _user(user_repository, 7081 + i) for i in range(4)]
    await referral_repository.create_referral(referrer_id=a, referred_id=b, level=1)
    await referral_repository.create_referral(referrer_id=b, referred_id=c, level=2)
    await referral_repository.create_referral(referrer_id=c, referred_id=d, level=2)

    with pytest.raises(ValidationError) as error:
        await attach(owner, _attach_dto(d, a))
    assert error.value.code is ErrorCode.REFERRAL_CYCLE


async def test_reassign_leaves_the_old_referrers_rewards_out_of_the_new_link(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    attach: AttachInvitedUserUseCase,
    detach: DetachInvitedUserUseCase,
    owner: UserDto,
) -> None:
    first = await _user(user_repository, 7091)
    second = await _user(user_repository, 7092)
    invitee = await _user(user_repository, 7093)
    edge = await referral_repository.create_referral(
        referrer_id=first, referred_id=invitee, level=1
    )
    await referral_repository.create_reward(
        referral_id=edge.id,
        referrer_id=first,
        subscription_id=None,  # type: ignore[arg-type]
        payment_key="pay-reassign",
        type=ReferralRewardType.POINTS,
        amount=Decimal(30),
    )
    await user_repository.credit_points(first, Decimal(30))

    await attach(owner, _attach_dto(second, invitee, reassign=True))
    preview = await PreviewDetachInvitedUserUseCase(referral_repository, user_repository, uow)(
        owner, InvitedUserLinkDto(referrer_id=second, referred_id=invitee)
    )
    assert preview.points == Decimal(0)

    await detach(
        owner, DetachInvitedUserDto(referrer_id=second, referred_id=invitee, reverse_rewards=True)
    )
    assert (await user_repository.find_by_id(first)).points == Decimal(30)


async def test_attach_skips_past_payments_another_referrer_was_rewarded_for(
    referral_repository: ReferralRepository,
    user_repository: UserRepository,
    transaction_repository: TransactionRepository,
    subscription_repository: SubscriptionRepository,
    uow: UnitOfWork,
    attach: AttachInvitedUserUseCase,
    detach: DetachInvitedUserUseCase,
    dispatch: _RecordingDispatch,
    owner: UserDto,
) -> None:
    await referral_repository.update_settings(UpdateReferralSettingsDto(enabled=True))
    first = await _user(user_repository, 7101)
    second = await _user(user_repository, 7102)
    invitee = await _user(user_repository, 7103)
    subscription = await subscription_repository.create(
        CreateSubscriptionDto(
            user_id=invitee,
            remnawave_user_id=7103,
            status=SubscriptionStatus.ACTIVE,
            traffic_limit=0,
            device_limit=0,
            expire_at=datetime_now(),
            url="https://example.test/sub",
            plan_snapshot=make_plan_snapshot(plan_id=1),
        )
    )
    for key in ("paid-to-first", "paid-unrewarded"):
        async with uow:
            order = await transaction_repository.create(
                _renewal_order(invitee, key, Decimal("500"), subscription.id)
            )
        await transaction_repository.mark_status(order.id, TransactionStatus.PAID)
        await transaction_repository.mark_fulfilled(order.id, subscription.id)
    edge = await referral_repository.create_referral(
        referrer_id=first, referred_id=invitee, level=1
    )
    await referral_repository.create_reward(
        referral_id=edge.id,
        referrer_id=first,
        subscription_id=subscription.id,
        payment_key="paid-to-first",
        type=ReferralRewardType.EXTRA_DAYS,
        amount=Decimal(15),
    )
    await detach(
        owner, DetachInvitedUserDto(referrer_id=first, referred_id=invitee, reverse_rewards=False)
    )

    preview = await PreviewAttachInvitedUserUseCase(
        referral_repository, user_repository, transaction_repository, uow
    )(owner, InvitedUserLinkDto(referrer_id=second, referred_id=invitee))
    assert not preview.has_referrer and preview.past_paid_orders == 1

    await attach(owner, _attach_dto(second, invitee, reward_past_payments=True))
    assert [call["payment_key"] for call in dispatch.calls] == ["paid-unrewarded"]
