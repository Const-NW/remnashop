from app.core.db.uow import UnitOfWork
from app.core.enums import TrialDeviceAction
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError, PermissionDeniedError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.antifraud.dto import (
    AntifraudAction,
    AntifraudDecision,
    AntifraudIncidentDto,
    AntifraudStatus,
    ReviewAntifraudIncidentDto,
)
from app.modules.antifraud.events import AntifraudIncidentReviewedEvent
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.antifraud.usecases.apply_antifraud_action import ApplyAntifraudActionUseCase
from app.modules.subscriptions import BlockTrialDeviceDto, BlockTrialDeviceUseCase
from app.modules.users import UserDto


class ReviewAntifraudIncidentUseCase(
    UseCase[ReviewAntifraudIncidentDto, AntifraudIncidentDto, UserDto]
):
    required_permission = Permission.ANTIFRAUD_REVIEW

    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        event_publisher: EventPublisher,
        block_trial_device_use_case: BlockTrialDeviceUseCase,
        apply_antifraud_action_use_case: ApplyAntifraudActionUseCase,
        uow: UnitOfWork,
    ) -> None:
        self._apply = apply_antifraud_action_use_case
        self._block = block_trial_device_use_case
        self._repository = antifraud_repository
        self._events = event_publisher
        self._uow = uow

    async def _execute(
        self, actor: UserDto, data: ReviewAntifraudIncidentDto
    ) -> AntifraudIncidentDto:
        release_at = None
        action = None
        match data.decision:
            case AntifraudDecision.CONFIRM | AntifraudDecision.BLOCK_ONLY:
                status = AntifraudStatus.CONFIRMED
            case AntifraudDecision.DISMISS:
                status = AntifraudStatus.DISMISSED
            case AntifraudDecision.DISABLE_TRIAL | AntifraudDecision.BLOCK_ACCOUNT:
                if not PermissionPolicy.has_permission(actor, Permission.ANTIFRAUD_ENFORCE):
                    raise PermissionDeniedError
                status = AntifraudStatus.PENDING
                action = AntifraudAction(data.decision.value)
        async with self._uow:
            incident = await self._repository.get_by_id(data.incident_id, for_update=True)
            historical = incident.status is AntifraudStatus.HISTORICAL
            if (
                (not historical and incident.status is not AntifraudStatus.OPEN)
                or (historical and action is not None)
                or (not historical and data.decision is AntifraudDecision.BLOCK_ONLY)
            ):
                raise ConflictError(
                    "Antifraud incident is not open for review",
                    code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_OPEN,
                )
            if data.decision is AntifraudDecision.BLOCK_ONLY:
                await self._block_historical(actor, incident)
            if (
                data.decision is AntifraudDecision.DISMISS
                and incident.user_id is not None
                and incident.subscription_id is not None
            ):
                release_at = await self._block.review_version(
                    incident.user_id, incident.subscription_id
                )
                if release_at is not None:
                    PermissionPolicy.require(actor, Permission.SUBSCRIPTIONS_HOLD_LIFT)
                    status = AntifraudStatus.PENDING
            updated = await self._repository.save_review(
                data.incident_id,
                status=status,
                action=action,
                reviewed_by_id=actor.id,
                reviewed_at=datetime_now(),
                release_hold_at=release_at,
                note=data.note.strip() or None if data.note else None,
            )
            await self._events.publish(
                AntifraudIncidentReviewedEvent(
                    actor=actor, incident_id=incident.id, decision=data.decision
                )
            )
        if release_at is not None:
            await self._apply.system(incident.id)
            async with self._uow:
                return await self._repository.get_by_id(incident.id)
        return updated

    async def _block_historical(self, actor: UserDto, incident: AntifraudIncidentDto) -> None:
        PermissionPolicy.require(actor, Permission.ANTIFRAUD_ENFORCE)
        if (
            incident.user_id is None
            or incident.subscription_id is None
            or not await self._repository.valid_history(incident)
        ):
            raise ConflictError(
                "Historical match changed", code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_OPEN
            )
        await self._block(
            actor,
            BlockTrialDeviceDto(
                user_id=incident.user_id,
                subscription_id=incident.subscription_id,
                historical=True,
                action=TrialDeviceAction.NONE,
                client_ip="",
            ),
        )
