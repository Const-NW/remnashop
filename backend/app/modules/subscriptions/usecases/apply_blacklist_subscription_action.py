from typing import Optional

from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import BlacklistSubscriptionAction, Role, SubscriptionStatus
from app.core.usecase import UseCase
from app.modules.blacklist import BlacklistRepository
from app.modules.subscriptions.dto import (
    ApplyBlacklistSubscriptionActionDto,
    SetSubscriptionEnabledDto,
)
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.trial_revocation import TrialRevocationService
from app.modules.subscriptions.usecases.delete_user_subscriptions import (
    DeleteUserSubscriptionsUseCase,
)
from app.modules.subscriptions.usecases.set_subscription_enabled import (
    SetSubscriptionEnabledUseCase,
)
from app.modules.users import UserRepository


class ApplyBlacklistSubscriptionActionUseCase(UseCase[ApplyBlacklistSubscriptionActionDto, None]):
    """Disables or deletes the live subscriptions of customers the blacklist just blocked."""

    required_permission = None

    def __init__(
        self,
        blacklist_repository: BlacklistRepository,
        user_repository: UserRepository,
        subscription_repository: SubscriptionRepository,
        set_subscription_enabled_use_case: SetSubscriptionEnabledUseCase,
        delete_user_subscriptions_use_case: DeleteUserSubscriptionsUseCase,
        uow: UnitOfWork,
        trial_revocation: TrialRevocationService,
    ) -> None:
        self._blacklist_repository = blacklist_repository
        self._user_repository = user_repository
        self._subscription_repository = subscription_repository
        self._set_subscription_enabled_use_case = set_subscription_enabled_use_case
        self._delete_user_subscriptions_use_case = delete_user_subscriptions_use_case
        self._uow = uow
        self._trial_revocation = trial_revocation

    async def _execute(self, actor: Actor, data: ApplyBlacklistSubscriptionActionDto) -> None:
        if data.trial_subscription_id is not None:
            for user_id in data.user_ids:
                await self._apply_trial(
                    actor, user_id, data.trial_subscription_id, data.manual_action
                )
            return
        async with self._uow:
            action = (await self._blacklist_repository.get_settings()).subscription_action
        if action is BlacklistSubscriptionAction.NONE:
            return

        failed: list[int] = []
        for user_id in data.user_ids:
            try:
                await self._apply(user_id, action)
            except Exception:
                logger.exception(f"Blacklist subscription {action} failed for user '{user_id}'")
                failed.append(user_id)
        # a retry skips what is already disabled or deleted
        if failed:
            raise RuntimeError(f"Blacklist subscription {action} failed for users {failed}")

    async def _apply_trial(
        self,
        actor: Actor,
        user_id: int,
        trial_id: int,
        manual_action: Optional[BlacklistSubscriptionAction],
    ) -> None:
        async with self._uow:
            if manual_action is None:
                settings = await self._blacklist_repository.get_settings()
                if not settings.trial_device_block_enabled:
                    return
                action = settings.trial_device_action
            else:
                action = manual_action
            if action is BlacklistSubscriptionAction.NONE:
                return
            user = await self._user_repository.find_by_id(user_id)
            if (
                user is None
                or not user.is_blocked
                or user.trial_device_block_id != trial_id
                or user.trial_device_exempt
                or user.role is not Role.USER
                or user.is_review_account
            ):
                return
            live = await self._subscription_repository.get_live_by_user(user_id)
            if len(live) != 1 or live[0].id != trial_id or not live[0].is_trial:
                return
            if await self._subscription_repository.has_paid_subscription(user_id):
                return
        if action is BlacklistSubscriptionAction.DELETE:
            await self._trial_revocation.revoke(actor, user, trial_id=trial_id)
        elif live[0].status is not SubscriptionStatus.DISABLED:
            await self._set_subscription_enabled_use_case.system(
                SetSubscriptionEnabledDto(subscription_id=trial_id, enabled=False)
            )

    async def _apply(self, user_id: int, action: BlacklistSubscriptionAction) -> None:
        async with self._uow:
            user = await self._user_repository.find_by_id(user_id)
            # unblocked since the reconcile: leave their access alone
            if user is None or not user.is_blocked:
                return
            subscriptions = await self._subscription_repository.get_live_by_user(user_id)
        if not subscriptions:
            return

        if action is BlacklistSubscriptionAction.DELETE:
            await self._delete_user_subscriptions_use_case.system(user_id)
            return
        for subscription in subscriptions:
            if subscription.status is not SubscriptionStatus.DISABLED:
                await self._set_subscription_enabled_use_case.system(
                    SetSubscriptionEnabledDto(subscription_id=subscription.id, enabled=False)
                )
