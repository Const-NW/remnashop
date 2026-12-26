from typing import Final

from dishka.integrations.taskiq import FromDishka, inject
from taskiq import Context, TaskiqDepends

from app.core.broker import broker
from app.modules.referrals.dto import (
    ApplyBonusDaysDto,
    AssignReferralRewardsDto,
    AttachReferralOnRegistrationDto,
    ResumeBonusRenewalDto,
    ReverseReferralRewardsDto,
)
from app.modules.referrals.usecases import (
    ApplyBonusDaysUseCase,
    AssignReferralRewardsUseCase,
    AttachReferralOnRegistrationUseCase,
    PruneReferralInvitesUseCase,
    ResumeBonusRenewalUseCase,
    ReverseReferralRewardsUseCase,
    SweepBonusDayApplicationsUseCase,
)

_RESUME_MAX_RETRIES: Final[int] = 10
_APPLY_MAX_RETRIES: Final[int] = 10


def _is_final_attempt(context: Context, max_retries: int) -> bool:
    # SmartRetryMiddleware stops once _retries + 1 reaches max_retries
    return int(context.message.labels.get("_retries", 0)) + 1 >= max_retries


@broker.task(retry_on_error=True, max_retries=3)
@inject(patch_module=True)
async def assign_referral_rewards_task(
    user_id: int,
    subscription_id: int,
    is_new_purchase: bool,
    payment_key: str,
    use_case: FromDishka[AssignReferralRewardsUseCase],
) -> None:
    await use_case.system(
        AssignReferralRewardsDto(
            user_id=user_id,
            subscription_id=subscription_id,
            is_new_purchase=is_new_purchase,
            payment_key=payment_key,
        )
    )


@broker.task
@inject(patch_module=True)
async def attach_referral_on_registration_task(
    user_id: int, referral_code: str, use_case: FromDishka[AttachReferralOnRegistrationUseCase]
) -> None:
    await use_case.system(
        AttachReferralOnRegistrationDto(user_id=user_id, referral_code=referral_code)
    )


@broker.task(retry_on_error=True, max_retries=3)
@inject(patch_module=True)
async def reverse_referral_rewards_task(
    payment_key: str, use_case: FromDishka[ReverseReferralRewardsUseCase]
) -> None:
    await use_case.system(ReverseReferralRewardsDto(payment_key=payment_key))


@broker.task(retry_on_error=True, max_retries=_RESUME_MAX_RETRIES)
@inject(patch_module=True)
async def resume_bonus_renewal_task(
    user_id: int,
    subscription_id: int,
    days: int,
    idempotency_key: str,
    use_case: FromDishka[ResumeBonusRenewalUseCase],
    context: Context = TaskiqDepends(),
) -> None:
    await use_case.system(
        ResumeBonusRenewalDto(
            user_id=user_id,
            subscription_id=subscription_id,
            days=days,
            idempotency_key=idempotency_key,
            final_attempt=_is_final_attempt(context, _RESUME_MAX_RETRIES),
        )
    )


@broker.task(retry_on_error=True, max_retries=_APPLY_MAX_RETRIES)
@inject(patch_module=True)
async def apply_bonus_days_task(
    user_id: int,
    days: int,
    idempotency_key: str,
    use_case: FromDishka[ApplyBonusDaysUseCase],
    context: Context = TaskiqDepends(),
) -> None:
    await use_case.system(
        ApplyBonusDaysDto(
            user_id=user_id,
            days=days,
            idempotency_key=idempotency_key,
            final_attempt=_is_final_attempt(context, _APPLY_MAX_RETRIES),
        )
    )


@broker.task(schedule=[{"cron": "*/10 * * * *"}])
@inject(patch_module=True)
async def sweep_bonus_day_applications_task(
    use_case: FromDishka[SweepBonusDayApplicationsUseCase],
) -> None:
    await use_case.system()


@broker.task(schedule=[{"cron": "25 4 * * *"}])
@inject(patch_module=True)
async def prune_referral_invites_task(
    use_case: FromDishka[PruneReferralInvitesUseCase],
) -> None:
    await use_case.system()
