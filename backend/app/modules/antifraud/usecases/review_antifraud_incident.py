from app.core.db.uow import UnitOfWork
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
from app.modules.users import UserDto


class ReviewAntifraudIncidentUseCase(
    UseCase[ReviewAntifraudIncidentDto, AntifraudIncidentDto, UserDto]
):
    required_permission = Permission.ANTIFRAUD_REVIEW

    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        event_publisher: EventPublisher,
        uow: UnitOfWork,
    ) -> None:
        self._repository = antifraud_repository
        self._events = event_publisher
        self._uow = uow

    async def _execute(
        self, actor: UserDto, data: ReviewAntifraudIncidentDto
    ) -> AntifraudIncidentDto:
        action = None
        match data.decision:
            case AntifraudDecision.CONFIRM:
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
            if incident.status is not AntifraudStatus.OPEN:
                raise ConflictError(
                    "Antifraud incident is not open for review",
                    code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_OPEN,
                )
            updated = await self._repository.save_review(
                data.incident_id,
                status=status,
                action=action,
                reviewed_by_id=actor.id,
                reviewed_at=datetime_now(),
                note=data.note.strip() or None if data.note else None,
            )
            await self._events.publish(
                AntifraudIncidentReviewedEvent(
                    actor=actor, incident_id=incident.id, decision=data.decision
                )
            )
        return updated
