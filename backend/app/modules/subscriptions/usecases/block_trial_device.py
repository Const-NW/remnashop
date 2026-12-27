from datetime import datetime
from typing import Optional

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import Role, SubscriptionStatus, TrialDeviceAction
from app.core.error_codes import ErrorCode
from app.core.exceptions import NotFoundError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.blacklist import BlacklistReconciledEvent
from app.modules.subscriptions.dto import (
    BlockTrialDeviceDto,
    LiftSubscriptionHoldDto,
    SubscriptionDto,
)
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.usecases.lift_subscription_hold import LiftSubscriptionHoldUseCase
from app.modules.subscriptions.usecases.place_subscription_hold import PlaceSubscriptionHoldUseCase
from app.modules.users import (
    UserBlockChangedEvent,
    UserRepository,
    assert_manageable,
    get_visible_target,
)


class BlockTrialDeviceUseCase(UseCase[BlockTrialDeviceDto, None]):
    required_permission = Permission.TRIAL_DEVICES_BLOCK

    def __init__(
        self,
        user_repository: UserRepository,
        subscription_repository: SubscriptionRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
        lift_subscription_hold_use_case: LiftSubscriptionHoldUseCase,
        place_subscription_hold_use_case: PlaceSubscriptionHoldUseCase,
    ) -> None:
        self._lift = lift_subscription_hold_use_case
        self._holds = place_subscription_hold_use_case
        self._users = user_repository
        self._subscriptions = subscription_repository
        self._uow = uow
        self._events = event_publisher

    async def review_version(self, owner_id: int, trial_id: int) -> Optional[datetime]:
        # Called with the incident locked. A failed release leaves the review open.
        trial = await self._subscriptions.get_by_id_for_update(trial_id)
        hold = trial.admin_hold
        if (
            trial.user_id != owner_id
            or not trial.is_trial
            or hold is None
            or not hold.trial_only
            or hold.comment != "HWID review"
        ):
            return None
        return hold.created_at

    async def release_review(self, actor: Actor, trial_id: int) -> None:
        await self._lift(actor, LiftSubscriptionHoldDto(subscription_id=trial_id))

    async def _execute(self, actor: Actor, data: BlockTrialDeviceDto) -> None:
        PermissionPolicy.require(actor, Permission.TRIAL_DEVICES_VIEW)
        if data.action is TrialDeviceAction.PAUSE:
            PermissionPolicy.require(actor, Permission.SUBSCRIPTIONS_HOLD_PLACE)
            result = await self._holds.pause_trial_for_review(
                actor, data.user_id, data.subscription_id
            )
            if result.admin_hold is None or result.admin_hold.comment != "HWID review":
                raise NotFoundError(
                    "Trial no longer eligible", code=ErrorCode.SUBSCRIPTION_NOT_FOUND
                )
            return
        PermissionPolicy.require(actor, Permission.USERS_BLOCK)
        if data.action is TrialDeviceAction.DELETE:
            PermissionPolicy.require(actor, Permission.SUBSCRIPTIONS_DELETE)
        elif data.action is TrialDeviceAction.DISABLE:
            PermissionPolicy.require(actor, Permission.SUBSCRIPTIONS_STATUS_MANAGE)
        async with self._uow:
            user = await get_visible_target(self._users, actor, data.user_id, for_update=True)
            assert_manageable(actor, user)
            if (
                user.role is not Role.USER
                or user.is_review_account
                or user.is_blocked
                or user.trial_device_exempt
                or user.trial_device_block_id != data.subscription_id
            ):
                raise NotFoundError("No pending match", code=ErrorCode.USER_NOT_FOUND)
            live = await self._subscriptions.get_live_by_user_for_update(user.id)
            if (
                len(live) != 1
                or live[0].id != data.subscription_id
                or not live[0].is_trial
                or not _eligible(live[0], data)
                or await self._subscriptions.trial_protected(user.id, data.subscription_id)
            ):
                raise NotFoundError(
                    "Trial no longer eligible", code=ErrorCode.SUBSCRIPTION_NOT_FOUND
                )
            updated = await self._users.approve_trial_device_block(user.id)
            await self._events.publish(
                UserBlockChangedEvent(
                    actor=actor, action="block", target=updated, ip_address=data.client_ip
                )
            )
            if data.action is not TrialDeviceAction.NONE:
                await self._events.publish(
                    BlacklistReconciledEvent(
                        blocked_user_ids=[user.id],
                        trial_subscription_id=data.subscription_id,
                        manual_action=data.action,
                    )
                )


def _eligible(trial: SubscriptionDto, data: BlockTrialDeviceDto) -> bool:
    if data.historical:
        return data.action is TrialDeviceAction.NONE and (
            trial.expire_at <= datetime_now() or trial.customer_status is SubscriptionStatus.EXPIRED
        )
    return trial.status is SubscriptionStatus.ACTIVE and trial.expire_at > datetime_now()
