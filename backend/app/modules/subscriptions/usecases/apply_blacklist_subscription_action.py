from contextlib import suppress
from typing import Literal, Optional

from loguru import logger
from remnapy import RemnawaveSDK

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import BlacklistSubscriptionAction, Role, SubscriptionStatus, TrialDeviceAction
from app.core.ports import EventPublisher
from app.core.usecase import UseCase
from app.modules.blacklist import BlacklistRepository
from app.modules.subscriptions.dto import ApplyBlacklistSubscriptionActionDto, SubscriptionDto
from app.modules.subscriptions.eligibility import lock_live_subscription
from app.modules.subscriptions.events import (
    SubscriptionSwitchOffEvent,
    SwitchOffLiftedBy,
    SwitchOffSource,
)
from app.modules.subscriptions.lifecycle import SubscriptionLifecycleService
from app.modules.subscriptions.panel import drop_connections
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.switch_offs import SwitchOffService
from app.modules.subscriptions.trial_revocation import TrialRevocationService
from app.modules.subscriptions.usecases.delete_user_subscriptions import (
    DeleteUserSubscriptionsUseCase,
)
from app.modules.subscriptions.usecases.place_subscription_hold import PlaceSubscriptionHoldUseCase
from app.modules.users import UserDto, UserRepository


class ApplyBlacklistSubscriptionActionUseCase(UseCase[ApplyBlacklistSubscriptionActionDto, None]):
    """Disables or deletes the live subscriptions of customers the blacklist just blocked."""

    required_permission = None

    def __init__(
        self,
        blacklist_repository: BlacklistRepository,
        user_repository: UserRepository,
        subscription_repository: SubscriptionRepository,
        switch_offs: SwitchOffService,
        remnawave_sdk: RemnawaveSDK,
        lifecycle_service: SubscriptionLifecycleService,
        event_publisher: EventPublisher,
        delete_user_subscriptions_use_case: DeleteUserSubscriptionsUseCase,
        uow: UnitOfWork,
        trial_revocation: TrialRevocationService,
        place_subscription_hold_use_case: PlaceSubscriptionHoldUseCase,
    ) -> None:
        self._holds = place_subscription_hold_use_case
        self._blacklist_repository = blacklist_repository
        self._user_repository = user_repository
        self._subscription_repository = subscription_repository
        self._switch_offs = switch_offs
        self._remnawave_sdk = remnawave_sdk
        self._lifecycle_service = lifecycle_service
        self._event_publisher = event_publisher
        self._delete_user_subscriptions_use_case = delete_user_subscriptions_use_case
        self._uow = uow
        self._trial_revocation = trial_revocation

    async def _execute(self, actor: Actor, data: ApplyBlacklistSubscriptionActionDto) -> None:
        if data.trial_subscription_id is not None:
            for user_id in data.user_ids:
                await self._apply_trial(
                    actor,
                    user_id,
                    data.trial_subscription_id,
                    data.manual_action,
                    data.expected_action,
                )
            return
        async with self._uow:
            action = (await self._blacklist_repository.get_settings()).subscription_action
        if action is BlacklistSubscriptionAction.NONE:
            return

        failed: list[int] = []
        for user_id in data.user_ids:
            try:
                await self._apply(actor, user_id, action)
            except Exception:
                logger.exception(f"Blacklist subscription {action} failed for user '{user_id}'")
                failed.append(user_id)
        # a retry skips what is already switched off or deleted
        if failed:
            raise RuntimeError(f"Blacklist subscription {action} failed for users {failed}")

    async def _apply_trial(
        self,
        actor: Actor,
        user_id: int,
        trial_id: int,
        manual_action: Optional[TrialDeviceAction],
        expected_action: Optional[TrialDeviceAction],
    ) -> None:
        async with self._uow:
            if manual_action is None:
                settings = await self._blacklist_repository.get_settings()
                if (
                    not settings.trial_device_block_enabled
                    or settings.trial_device_action is not expected_action
                ):
                    return
                action = settings.trial_device_action
            else:
                action = manual_action
            if action is TrialDeviceAction.NONE:
                return
            user = await self._user_repository.find_by_id(user_id)
            if (
                user is None
                or user.is_blocked == (action is TrialDeviceAction.PAUSE)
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
        if action is TrialDeviceAction.PAUSE:
            await self._holds.pause_trial_for_review(actor, user_id, trial_id)
        elif action is TrialDeviceAction.DELETE:
            await self._trial_revocation.revoke(actor, user, trial_id=trial_id)
        elif action is TrialDeviceAction.DISABLE and not _switched_off(live[0]):
            await self._disable_trial(actor, user, trial_id)

    async def _disable_trial(self, actor: Actor, user: UserDto, trial_id: int) -> None:
        # A paid conversion reuses the panel ID. Serialize the panel write with
        # conversion and never promote this restriction to a paid subscription.
        async with self._uow:
            owner = await self._user_repository.find_live_for_update(user.id)
            if (
                not owner
                or not owner.is_blocked
                or owner.trial_device_exempt
                or owner.trial_device_block_id != trial_id
                or owner.role is not Role.USER
                or owner.is_review_account
            ):
                return
            live = await self._subscription_repository.get_live_by_user_for_update(user.id)
            if (
                len(live) != 1
                or live[0].id != trial_id
                or not live[0].is_trial
                or await self._subscription_repository.has_paid_subscription(user.id)
            ):
                return
            trial = live[0]
            if _switched_off(trial):
                return
            if trial.switch_off(SwitchOffSource.BLACKLIST) is None:
                await self._switch_offs.claim(trial.id, SwitchOffSource.BLACKLIST, trial_only=True)
                await self._publish(actor, owner, trial.id, "add")
            if trial.status is SubscriptionStatus.DISABLED:
                return
            disabled = await self._remnawave_sdk.users.disable_user(trial.remnawave_user_id)
            await self._lifecycle_service.sync_status(trial.id, SubscriptionStatus(disabled.status))
            await drop_connections(self._remnawave_sdk, trial.remnawave_user_id)

    async def _apply(self, actor: Actor, user_id: int, action: BlacklistSubscriptionAction) -> None:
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
            if not _switched_off(subscription):
                await self._switch_off(actor, user, subscription)

    async def _switch_off(self, actor: Actor, user: UserDto, subscription: SubscriptionDto) -> None:
        async with self._uow:
            locked = await lock_live_subscription(self._subscription_repository, subscription.id)
            if _switched_off(locked):
                return
            # a claim left by an attempt that never reached the panel is already there
            claimed = locked.switch_off(SwitchOffSource.BLACKLIST) is None
            if claimed:
                await self._switch_offs.claim(locked.id, SwitchOffSource.BLACKLIST)
                await self._publish(actor, user, locked.id, "add")
            if locked.status is SubscriptionStatus.DISABLED:
                # already off in the panel, for another reason
                return

        try:
            disabled = await self._remnawave_sdk.users.disable_user(locked.remnawave_user_id)
        except Exception:
            # a claim of an earlier attempt stays for the retry
            if claimed:
                with suppress(Exception):
                    async with self._uow:
                        await self._switch_offs.abandon(locked.id, SwitchOffSource.BLACKLIST)
                        await self._publish(
                            actor, user, locked.id, "lift", lifted_by=SwitchOffLiftedBy.SUPERSEDED
                        )
            raise
        await drop_connections(self._remnawave_sdk, locked.remnawave_user_id)

        async with self._uow:
            await lock_live_subscription(self._subscription_repository, locked.id)
            await self._lifecycle_service.sync_status(
                locked.id, SubscriptionStatus(disabled.status)
            )

    async def _publish(
        self,
        actor: Actor,
        user: UserDto,
        subscription_id: int,
        action: Literal["add", "lift"],
        *,
        lifted_by: Optional[SwitchOffLiftedBy] = None,
    ) -> None:
        await self._event_publisher.publish(
            SubscriptionSwitchOffEvent(
                actor=actor,
                target=user,
                action=action,
                source=SwitchOffSource.BLACKLIST,
                subscription_id=subscription_id,
                lifted_by=lifted_by,
                # read on a lift only: an abandoned claim, the panel never went off
                restored=False,
            )
        )


def _switched_off(subscription: SubscriptionDto) -> bool:
    return (
        subscription.switch_off(SwitchOffSource.BLACKLIST) is not None
        and subscription.status is SubscriptionStatus.DISABLED
    )
