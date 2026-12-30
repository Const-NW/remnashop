from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.uow import UnitOfWork
from app.core.enums import (
    Locale,
    PromocodeAvailability,
    PromocodeRewardType,
    Role,
    SubscriptionStatus,
)
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError, ValidationError
from app.core.utils.time import datetime_now
from app.modules.advertising.dto import CreateAdLinkDto
from app.modules.advertising.repository import AdLinkRepository
from app.modules.advertising.usecases import DeleteAdLinkUseCase
from app.modules.audience.dto import AudienceFiltersDto, AudienceSubscriptionFilter
from app.modules.audience.validation import validate_audience_filters
from app.modules.plans.repository import PlanRepository
from app.modules.promocodes.dto import (
    CreatePromocodeDto,
    PromocodeDto,
    UpdatePromocodeDto,
    ValidatePromocodeDto,
)
from app.modules.promocodes.repository import PromocodeRepository
from app.modules.promocodes.usecases import UpdatePromocodeUseCase, ValidatePromocodeUseCase
from app.modules.referrals.repository import ReferralRepository
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.transactions.repository import TransactionRepository
from app.modules.users.dto import CreateUserDto, UserDto
from app.modules.users.repository import UserRepository
from tests.modules.broadcasts.factories import add_paid_transaction, add_subscription
from tests.modules.promocodes.factories import make_audience
from tests.modules.subscriptions.factories import make_eligibility


def _validate(session: AsyncSession, uow: UnitOfWork) -> ValidatePromocodeUseCase:
    return ValidatePromocodeUseCase(
        PromocodeRepository(session),
        SubscriptionRepository(session),
        PlanRepository(session),
        make_eligibility(session),
        ReferralRepository(session),
        TransactionRepository(session),
        make_audience(session),
        uow,
    )


async def _promo(session: AsyncSession, **fields: Any) -> PromocodeDto:
    return await PromocodeRepository(session).create(
        CreatePromocodeDto(
            code="AUD", reward_type=PromocodeRewardType.PERSONAL_DISCOUNT, reward=10, **fields
        )
    )


async def _allowed(session: AsyncSession, uow: UnitOfWork, user: UserDto) -> bool:
    try:
        await _validate(session, uow)(user, ValidatePromocodeDto(code="AUD"))
    except ValidationError as error:
        assert error.code is ErrorCode.PROMOCODE_NOT_AVAILABLE
        return False
    return True


async def test_filters_are_checked_on_the_customer_using_the_code(
    session: AsyncSession, user_repository: UserRepository, uow: UnitOfWork
) -> None:
    await _promo(
        session,
        audience=AudienceFiltersDto(
            subscription=[AudienceSubscriptionFilter.ACTIVE], plan_ids=[7], expires_within_days=3
        ),
    )
    soon = datetime_now() + timedelta(days=2)
    expiring = await user_repository.create(CreateUserDto(name="expiring"))
    await add_subscription(session, expiring.id, plan_id=7, expire_at=soon)
    later = await user_repository.create(CreateUserDto(name="later"))
    await add_subscription(
        session, later.id, plan_id=7, expire_at=datetime_now() + timedelta(days=20)
    )
    other_plan = await user_repository.create(CreateUserDto(name="other"))
    await add_subscription(session, other_plan.id, plan_id=8, expire_at=soon)

    assert await _allowed(session, uow, expiring)
    assert not await _allowed(session, uow, later)
    assert not await _allowed(session, uow, other_plan)


async def test_filters_narrow_the_availability(
    session: AsyncSession, user_repository: UserRepository, uow: UnitOfWork
) -> None:
    paid = await user_repository.create(CreateUserDto(name="paid", language=Locale.RU))
    await add_paid_transaction(session, paid.id)
    unpaid = await user_repository.create(CreateUserDto(name="unpaid", language=Locale.RU))
    unlisted = await user_repository.create(CreateUserDto(name="unlisted", language=Locale.RU))
    await add_paid_transaction(session, unlisted.id)
    await _promo(
        session,
        availability=PromocodeAvailability.ALLOWED,
        allowed_user_ids=[paid.id, unpaid.id],
        audience=AudienceFiltersDto(paid=True, locales=[Locale.RU]),
    )

    assert await _allowed(session, uow, paid)
    assert not await _allowed(session, uow, unpaid)
    assert not await _allowed(session, uow, unlisted)


async def test_update_refuses_a_missing_plan_but_keeps_a_stored_one(
    session: AsyncSession,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher,
) -> None:
    owner = await user_repository.create(CreateUserDto(name="owner", role=Role.OWNER))
    # as left by a plan deleted after it was picked
    promo = await _promo(session, audience=AudienceFiltersDto(plan_ids=[999_998]))
    update = UpdatePromocodeUseCase(
        PromocodeRepository(session),
        PlanRepository(session),
        make_audience(session),
        uow,
        event_publisher,
    )

    updated = await update(
        owner,
        UpdatePromocodeDto(
            promocode_id=promo.id, audience=AudienceFiltersDto(plan_ids=[999_998], paid=True)
        ),
    )
    assert updated.audience == AudienceFiltersDto(plan_ids=[999_998], paid=True)
    untouched = await update(owner, UpdatePromocodeDto(promocode_id=promo.id, max_activations=5))
    assert untouched.audience == updated.audience
    cleared = await update(
        owner, UpdatePromocodeDto(promocode_id=promo.id, audience=AudienceFiltersDto())
    )
    assert cleared.audience == AudienceFiltersDto()

    for invalid in (
        AudienceFiltersDto(plan_ids=[999_999]),
        AudienceFiltersDto(ad_link_ids=[999_999]),
        AudienceFiltersDto(expires_within_days=0),
        AudienceFiltersDto(registered_from=datetime_now()),
    ):
        with pytest.raises(ValidationError) as refused:
            await update(owner, UpdatePromocodeDto(promocode_id=promo.id, audience=invalid))
        assert refused.value.code is ErrorCode.PROMOCODE_AUDIENCE_INVALID


async def test_plan_with_expired_matches_the_expired_subscription(
    session: AsyncSession, user_repository: UserRepository, uow: UnitOfWork
) -> None:
    await _promo(session, audience=AudienceFiltersDto(plan_ids=[7], expired_within_days=7))
    past = datetime_now() - timedelta(days=2)
    lapsed = await user_repository.create(CreateUserDto(name="lapsed"))
    await add_subscription(
        session, lapsed.id, plan_id=7, status=SubscriptionStatus.EXPIRED, expire_at=past
    )
    # the expiry webhook was lost
    stale = await user_repository.create(CreateUserDto(name="stale"))
    await add_subscription(session, stale.id, plan_id=7, expire_at=past)
    other_plan = await user_repository.create(CreateUserDto(name="other"))
    await add_subscription(
        session, other_plan.id, plan_id=8, status=SubscriptionStatus.EXPIRED, expire_at=past
    )

    assert await _allowed(session, uow, lapsed)
    assert await _allowed(session, uow, stale)
    assert not await _allowed(session, uow, other_plan)


@pytest.mark.parametrize(
    ("bucket", "allowed"),
    [(AudienceSubscriptionFilter.ACTIVE, False), (AudienceSubscriptionFilter.EXPIRED, True)],
)
async def test_a_live_row_past_its_date_counts_as_expired(
    session: AsyncSession,
    user_repository: UserRepository,
    uow: UnitOfWork,
    bucket: AudienceSubscriptionFilter,
    allowed: bool,
) -> None:
    await _promo(session, audience=AudienceFiltersDto(subscription=[bucket]))
    user = await user_repository.create(CreateUserDto(name="stale"))
    await add_subscription(session, user.id, expire_at=datetime_now() - timedelta(days=1))

    assert await _allowed(session, uow, user) is allowed


def test_registration_dates_may_mix_naive_and_aware() -> None:
    now = datetime_now()
    dates = AudienceFiltersDto(
        registered_from=(now - timedelta(days=30)).replace(tzinfo=None), registered_to=now
    )
    validate_audience_filters(dates, code=ErrorCode.PROMOCODE_AUDIENCE_INVALID)


@pytest.mark.parametrize("is_active", [True, False])
async def test_ad_link_of_a_live_promocode_is_not_deleted(
    session: AsyncSession,
    uow: UnitOfWork,
    user_repository: UserRepository,
    event_publisher,
    is_active: bool,
) -> None:
    owner = await user_repository.create(CreateUserDto(name="owner", role=Role.OWNER))
    links = AdLinkRepository(session)
    promocodes = PromocodeRepository(session)
    link = await links.create(CreateAdLinkDto(name="Blog", code="blog-aud"))
    promo = await _promo(session, audience=AudienceFiltersDto(ad_link_ids=[link.id]))
    await promocodes.update(UpdatePromocodeDto(promocode_id=promo.id, is_active=is_active))
    delete = DeleteAdLinkUseCase(links, promocodes, uow, event_publisher)

    if not is_active:
        await delete(owner, link.id)
        return
    with pytest.raises(ConflictError) as refused:
        await delete(owner, link.id)
    assert refused.value.code is ErrorCode.AD_LINK_USED_BY_PROMOCODE
