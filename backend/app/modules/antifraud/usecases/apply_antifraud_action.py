from datetime import timedelta
from typing import Final, Optional

from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import Role, SubscriptionStatus
from app.core.exceptions import NotFoundError, RetryableTaskError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.antifraud.dto import (
    AntifraudAction,
    AntifraudFailure,
    AntifraudIncidentDto,
    AntifraudStatus,
)
from app.modules.antifraud.events import AntifraudPenaltyAppliedEvent
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.subscriptions import (
    BlockTrialDeviceUseCase,
    DisableAntifraudTrialUseCase,
    SubscriptionRepository,
)
from app.modules.users import UserDto, UserRepository

_RETRY_DELAYS: Final[tuple[timedelta, ...]] = (timedelta(minutes=1), timedelta(minutes=5))


class ApplyAntifraudActionUseCase(UseCase[int, None]):
    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        user_repository: UserRepository,
        subscription_repository: SubscriptionRepository,
        disable_antifraud_trial_use_case: DisableAntifraudTrialUseCase,
        event_publisher: EventPublisher,
        block_trial_device_use_case: BlockTrialDeviceUseCase,
        uow: UnitOfWork,
    ) -> None:
        self._antifraud = antifraud_repository
        self._users = user_repository
        self._subscriptions = subscription_repository

        self._block = block_trial_device_use_case
        self._disable_trial = disable_antifraud_trial_use_case
        self._events = event_publisher
        self._uow = uow

    async def _execute(self, actor: Actor, data: int) -> None:
        try:
            async with self._uow:
                incident = await self._antifraud.get_by_id(data, for_update=True)
                if self._is_due(incident):
                    await self._apply(actor, incident)
        except Exception as error:
            logger.error(f"Could not enforce antifraud incident '{data}': {type(error).__name__}")
            async with self._uow:
                incident = await self._antifraud.get_by_id(data, for_update=True)
                if self._is_due(incident):
                    await self._record_failure(incident, error)

    def _is_due(self, incident: AntifraudIncidentDto) -> bool:
        return incident.status is AntifraudStatus.PENDING and (
            incident.action_due_at is None or incident.action_due_at <= datetime_now()
        )

    async def _record_failure(self, incident: AntifraudIncidentDto, error: Exception) -> None:
        attempt = incident.action_attempts
        if isinstance(error, RetryableTaskError) and attempt < len(_RETRY_DELAYS):
            await self._antifraud.defer_action(
                incident.id, attempt + 1, datetime_now() + _RETRY_DELAYS[attempt]
            )
            return
        await self._antifraud.finish_action(
            incident.id, AntifraudStatus.OPEN, AntifraudFailure.ACTION_FAILED
        )

    async def _apply(self, actor: Actor, incident: AntifraudIncidentDto) -> None:
        if incident.release_hold_at is not None:
            await self._restore(incident)
            return
        action = incident.action
        if incident.automatic:
            settings = await self._antifraud.get_settings(lock=True)
            if (
                not settings.enabled
                or settings.action is not action
                or not settings.eligible(
                    incident.previous_seen_at, incident.first_seen_at, datetime_now()
                )
            ):
                await self._antifraud.finish_action(
                    incident.id, AntifraudStatus.OPEN, AntifraudFailure.POLICY_CHANGED
                )
                return
        user = await self._target(incident)
        if user is None or incident.subscription_id is None or action is None:
            await self._antifraud.finish_action(
                incident.id,
                AntifraudStatus.OPEN,
                AntifraudFailure.TARGET_CHANGED,
            )
            return
        if action is AntifraudAction.BLOCK_ACCOUNT:
            await self._users.set_blocked(
                user.id,
                True,
                trial_device_block_id=incident.subscription_id,
                trial_device_matches=[incident.previous_user_id]
                if incident.previous_user_id
                else [],
            )
        elif not await self._disable_trial.system(incident.subscription_id):
            await self._antifraud.finish_action(
                incident.id,
                AntifraudStatus.OPEN,
                AntifraudFailure.TARGET_CHANGED,
            )
            return
        await self._antifraud.finish_action(incident.id, AntifraudStatus.CONFIRMED, None)
        if not (await self._antifraud.get_settings()).notify_customer:
            return
        await self._events.publish(
            AntifraudPenaltyAppliedEvent(
                actor=actor,
                target=user,
                incident_id=incident.id,
                subscription_id=incident.subscription_id,
                action=action,
            )
        )

    async def _target(self, incident: AntifraudIncidentDto) -> Optional[UserDto]:
        if incident.user_id is None or incident.subscription_id is None:
            return None
        if (
            incident.previous_subscription_id is None
            or incident.previous_user_id is None
            or incident.previous_user_id == incident.user_id
        ):
            return None
        try:
            previous = await self._subscriptions.get_by_id_for_update(
                incident.previous_subscription_id
            )
        except NotFoundError:
            return None
        prior_owner = await self._users.find_by_id(incident.previous_user_id)
        if (
            not previous.is_trial
            or previous.user_id != incident.previous_user_id
            or prior_owner is None
            or prior_owner.role is not Role.USER
            or prior_owner.is_review_account
            or prior_owner.trial_device_exempt
        ):
            return None
        user = await self._users.find_live_for_update(incident.user_id)
        if (
            user is None
            or user.role is not Role.USER
            or user.is_blocked
            or user.is_review_account
            or user.trial_device_exempt
        ):
            return None
        if (
            await self._subscriptions.trial_protected(user.id, incident.subscription_id)
            or len(await self._subscriptions.get_live_by_user(user.id)) != 1
        ):
            return None
        try:
            trial = await self._subscriptions.get_by_id_for_update(incident.subscription_id)
        except NotFoundError:
            return None
        # A paid successor or a transfer after the incident never inherits the sanction.
        if (
            previous.remnawave_user_id == trial.remnawave_user_id
            or trial.user_id != user.id
            or trial.plan_snapshot.price_paid != 0
            or trial.replaced_paid
            or trial.addon_entitlements
            or not trial.is_trial
            or trial.status not in (SubscriptionStatus.ACTIVE, SubscriptionStatus.DISABLED)
            or (
                incident.action is AntifraudAction.BLOCK_ACCOUNT
                and trial.status is not SubscriptionStatus.ACTIVE
            )
            or trial.expire_at <= datetime_now()
        ):
            return None
        return user

    async def _restore(self, incident: AntifraudIncidentDto) -> None:
        if (
            incident.automatic
            or incident.action is not None
            or incident.reviewed_by_id is None
            or incident.user_id is None
            or incident.subscription_id is None
        ):
            raise ValueError("Incomplete review")
        reviewer = await self._users.find_by_id(incident.reviewed_by_id)
        if reviewer is None or reviewer.is_blocked or reviewer.role not in (Role.ADMIN, Role.OWNER):
            raise ValueError("Reviewer unavailable")
        PermissionPolicy.require(reviewer, Permission.ANTIFRAUD_REVIEW)
        PermissionPolicy.require(reviewer, Permission.SUBSCRIPTIONS_HOLD_LIFT)
        version = await self._block.review_version(incident.user_id, incident.subscription_id)
        if version != incident.release_hold_at:
            await self._antifraud.finish_action(
                incident.id, AntifraudStatus.OPEN, AntifraudFailure.TARGET_CHANGED
            )
            return
        try:
            await self._block.release_review(reviewer, incident.subscription_id)
        except Exception as exc:
            raise RetryableTaskError("Review release failed") from exc
        await self._antifraud.finish_action(incident.id, AntifraudStatus.DISMISSED, None)
