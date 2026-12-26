from typing import Final, Optional

from loguru import logger
from redis.asyncio import Redis

from app.core.actor import Actor
from app.core.constants import TTL_5M
from app.core.db.uow import UnitOfWork
from app.core.enums import BonusDayApplicationStatus, SubscriptionStatus
from app.core.error_codes import ErrorCode
from app.core.exceptions import AppError, RetryableTaskError, ValidationError
from app.core.ports import EventPublisher
from app.core.usecase import UseCase
from app.core.utils.lock import cron_lock
from app.modules.referrals.bonus_application_repository import BonusDayApplicationRepository
from app.modules.referrals.bonus_renewal import bonus_renewal
from app.modules.referrals.bonus_targets import BonusDaysTargets
from app.modules.referrals.dto import ApplyBonusDaysDto, BonusDayApplicationDto
from app.modules.referrals.events import BonusDaysRedeemedEvent, BonusDaysRenewalStuckEvent
from app.modules.referrals.failures import is_infrastructure_error
from app.modules.subscriptions import (
    PurchaseIdempotencyRepository,
    PurchaseSubscriptionUseCase,
    SubscriptionDto,
    SubscriptionRepository,
)
from app.modules.users import UserDto, UserRepository

# another attempt holds the same renewal and may still land it
_IN_FLIGHT_CODES: Final[frozenset[ErrorCode]] = frozenset(
    {ErrorCode.PURCHASE_IN_PROGRESS, ErrorCode.PURCHASE_SUPERSEDED}
)


class ApplyBonusDaysUseCase(UseCase[ApplyBonusDaysDto, None]):
    """Extends the customer's only eligible active subscription by the days just
    credited; with any choice to make they stay on the balance."""

    required_permission = None

    def __init__(
        self,
        user_repository: UserRepository,
        subscription_repository: SubscriptionRepository,
        application_repository: BonusDayApplicationRepository,
        targets: BonusDaysTargets,
        purchase_subscription_use_case: PurchaseSubscriptionUseCase,
        idempotency_repository: PurchaseIdempotencyRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
        redis: Redis,
    ) -> None:
        self._user_repository = user_repository
        self._subscription_repository = subscription_repository
        self._application_repository = application_repository
        self._targets = targets
        self._purchase_subscription_use_case = purchase_subscription_use_case
        self._idempotency = idempotency_repository
        self._uow = uow
        self._event_publisher = event_publisher
        self._redis = redis

    async def _execute(self, actor: Actor, data: ApplyBonusDaysDto) -> None:
        # a renewal writes the panel an absolute date: two at once would overwrite
        # each other and lose one reward's days
        async with cron_lock(
            self._redis, f"apply_bonus_days:{data.user_id}", ttl_seconds=TTL_5M
        ) as acquired:
            if not acquired:
                raise RetryableTaskError(f"Bonus days of user '{data.user_id}' are being applied")
            try:
                await self._apply(data)
            except (AppError, RetryableTaskError):
                raise
            except Exception as error:
                # the row and the renewal's key make a repeat safe at any step
                raise RetryableTaskError(str(error)) from error

    async def _apply(self, data: ApplyBonusDaysDto) -> None:
        async with self._uow:
            application = await self._application_repository.find(data.idempotency_key)
        if application is None:
            application = await self._debit(data)
        if application is None or application.status is not BonusDayApplicationStatus.PENDING:
            return
        async with self._uow:
            # the row's owner, not the message's: a merge may have moved both
            user = await self._user_repository.find_by_id(application.user_id)
            target = await self._subscription_repository.get_by_id(application.subscription_id)
            pinned = await self._idempotency.find_pending_renew_expire_at(application.key)
        if user is None:
            return
        try:
            await self._purchase_subscription_use_case(
                user,
                bonus_renewal(
                    user.id,
                    target,
                    application.days,
                    application.key,
                    # a pinned date is owed: a disable since must not strand the days
                    refuse_disabled_target=pinned is None,
                ),
            )
        except Exception as error:
            async with self._uow:
                landed = await self._idempotency.find_subscription_id(application.key) is not None
            if not landed:
                await self._fail(application, error, final_attempt=data.final_attempt)
                return
            logger.warning(
                f"{user.log} Bonus days '{application.key}' landed, then failed: {error}"
            )
        await self._finish(user, application)

    async def _debit(self, data: ApplyBonusDaysDto) -> Optional[BonusDayApplicationDto]:
        target = await self._only_target(data.user_id)
        if target is None:
            return None
        try:
            async with self._uow:
                # its date is pinned but maybe not on the panel yet: a renewal in
                # between would be overwritten by the repeat
                if await self._application_repository.has_pending(target.id):
                    raise RetryableTaskError(
                        f"Subscription '{target.id}' has unfinished bonus days"
                    )
                await self._user_repository.credit_bonus_days(data.user_id, -data.days)
                return await self._application_repository.create(
                    key=data.idempotency_key,
                    user_id=data.user_id,
                    subscription_id=target.id,
                    days=data.days,
                )
        except ValidationError:
            # spent by the customer or taken back by a refund since the reward
            logger.info(f"Bonus days of user '{data.user_id}' not applied: the balance is short")
            return None

    async def _only_target(self, user_id: int) -> Optional[SubscriptionDto]:
        async with self._uow:
            subscriptions = await self._subscription_repository.get_live_by_user(user_id)
        targets = []
        for subscription in subscriptions:
            # not accepts(): it takes an unreadable subscription for a refused
            # one, which would leave one target where the customer has a choice
            try:
                await self._targets.assert_accepts(subscription)
            except ValidationError:
                continue
            targets.append(subscription)
        # an expired one is left alone: its days would run out unused
        if len(targets) != 1 or targets[0].customer_status is not SubscriptionStatus.ACTIVE:
            return None
        return targets[0]

    async def _finish(self, user: UserDto, application: BonusDayApplicationDto) -> None:
        async with self._uow:
            owner_id = await self._application_repository.settle(
                application.key, BonusDayApplicationStatus.DONE
            )
            if owner_id is None:
                return
            await self._event_publisher.publish(
                BonusDaysRedeemedEvent(
                    user=user, subscription_id=application.subscription_id, days=application.days
                )
            )
        logger.info(
            f"{user.log} Applied '{application.days}' bonus days to subscription "
            f"'{application.subscription_id}'"
        )

    async def _fail(
        self, application: BonusDayApplicationDto, error: Exception, *, final_attempt: bool
    ) -> None:
        code = error.code if isinstance(error, AppError) else None
        # left pending even by the last attempt: the sweep comes back once the claim is stale
        in_flight = code in _IN_FLIGHT_CODES
        # a merge moved the subscription since the row was read; the repeat reads the new owner
        moved = code is ErrorCode.TARGET_SUBSCRIPTION_NOT_OWNED
        if in_flight or (not final_attempt and (moved or is_infrastructure_error(error))):
            raise RetryableTaskError(str(error)) from error
        async with self._uow:
            pinned = await self._idempotency.find_pending_renew_expire_at(application.key)
            if pinned is None:
                # the panel was never written: give the days back
                owner_id = await self._application_repository.settle(
                    application.key, BonusDayApplicationStatus.REFUNDED
                )
                if owner_id is not None:
                    await self._user_repository.credit_bonus_days(owner_id, application.days)
                logger.warning(f"Bonus days '{application.key}' returned to the balance: {error}")
                return
            await self._application_repository.settle(
                application.key, BonusDayApplicationStatus.STUCK
            )
            await self._event_publisher.publish(
                BonusDaysRenewalStuckEvent(
                    user_id=application.user_id,
                    subscription_id=application.subscription_id,
                    days=application.days,
                    idempotency_key=application.key,
                    error=str(error)[:255],
                )
            )
        logger.error(f"Bonus days renewal '{application.key}' is stuck: {error}")
