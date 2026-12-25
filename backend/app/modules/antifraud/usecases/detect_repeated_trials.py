from typing import Final, Optional

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.ports import EventPublisher
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.antifraud.dto import (
    AntifraudAction,
    DetectRepeatedTrialsDto,
    RepeatedTrialsBatchDto,
)
from app.modules.antifraud.events import AntifraudIncidentDetectedEvent
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.users import UserRepository

_DETECTION_BATCH_SIZE: Final[int] = 100


class DetectRepeatedTrialsUseCase(
    UseCase[Optional[DetectRepeatedTrialsDto], RepeatedTrialsBatchDto]
):
    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        user_repository: UserRepository,
        event_publisher: EventPublisher,
        antifraud_scan_store: AntifraudScanStore,
        uow: UnitOfWork,
    ) -> None:
        self._antifraud = antifraud_repository
        self._users = user_repository
        self._events = event_publisher
        self._scan_store = antifraud_scan_store
        self._uow = uow

    async def _execute(
        self, actor: Actor, data: Optional[DetectRepeatedTrialsDto]
    ) -> RepeatedTrialsBatchDto:
        manual = data is not None and data.manual
        if not manual and await self._scan_store.is_running():
            return RepeatedTrialsBatchDto()
        created = 0
        async with self._uow:
            settings = await self._antifraud.get_settings()
            if not manual and not settings.enabled:
                return RepeatedTrialsBatchDto()
            enforce = settings.enabled and not manual
            action = settings.action if enforce else AntifraudAction.OBSERVE
            candidates = await self._antifraud.list_repeated_trials(
                datetime_now(), _DETECTION_BATCH_SIZE
            )
            for evidence in candidates:
                user = await self._users.find_by_id(evidence.user_id)
                if user is None:
                    continue
                incident_id = await self._antifraud.add_incident(
                    evidence,
                    action
                    if settings.eligible(
                        evidence.previous_seen_at, evidence.first_seen_at, datetime_now()
                    )
                    else AntifraudAction.OBSERVE,
                )
                if incident_id is not None:
                    await self._users.queue_trial_matches(
                        {evidence.user_id: (evidence.subscription_id, {evidence.previous_user_id})}
                    )
                    created += 1
                    if evidence.historical:
                        continue
                    await self._events.publish(
                        AntifraudIncidentDetectedEvent(
                            actor=actor,
                            target=user,
                            incident_id=incident_id,
                            subscription_id=evidence.subscription_id,
                        )
                    )
        return RepeatedTrialsBatchDto(
            incidents=created, has_more=len(candidates) == _DETECTION_BATCH_SIZE
        )
