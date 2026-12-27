from datetime import timedelta
from functools import partial
from typing import Final

from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import BroadcastStatus
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError, ValidationError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.broadcasts.dispatch import RecallBroadcastDispatch
from app.modules.broadcasts.dto import BroadcastDto
from app.modules.broadcasts.events import BroadcastChangedEvent
from app.modules.broadcasts.lifecycle import cancel_sending
from app.modules.broadcasts.recipient_repository import BroadcastRecipientRepository
from app.modules.broadcasts.repository import BroadcastRepository

RECALL_WINDOW: Final[timedelta] = timedelta(hours=48)
# since the chain's last batch: a repeat while it works would delete the same rows twice
RECALL_REPEAT_AFTER: Final[timedelta] = timedelta(minutes=5)
# FAILED: messages went out before the failure, or only the emails failed
_RECALLABLE: Final[frozenset[BroadcastStatus]] = frozenset(
    {
        BroadcastStatus.SENDING,
        BroadcastStatus.COMPLETED,
        BroadcastStatus.CANCELED,
        BroadcastStatus.FAILED,
    }
)


class RecallBroadcastUseCase(UseCase[int, BroadcastDto]):
    required_permission = Permission.BROADCASTS_RECALL

    def __init__(
        self,
        broadcast_repository: BroadcastRepository,
        recipient_repository: BroadcastRecipientRepository,
        recall_dispatch: RecallBroadcastDispatch,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
    ) -> None:
        self._broadcast_repository = broadcast_repository
        self._recipient_repository = recipient_repository
        self._recall_dispatch = recall_dispatch
        self._uow = uow
        self._event_publisher = event_publisher

    async def _execute(self, actor: Actor, data: int) -> BroadcastDto:
        now = datetime_now()
        async with self._uow:
            broadcast = await self._broadcast_repository.get_by_id_for_update(data)
            if broadcast.status not in _RECALLABLE or broadcast.started_at is None:
                raise ConflictError(
                    f"Broadcast '{data}' is {broadcast.status}",
                    code=ErrorCode.BROADCAST_INVALID_STATUS,
                )
            # a repeat picks up deletes Telegram didn't confirm the first time
            if (
                broadcast.recall_requested_at is not None
                and now - broadcast.recall_requested_at < RECALL_REPEAT_AFTER
            ):
                raise ConflictError(
                    f"Broadcast '{data}' recall is still running",
                    code=ErrorCode.BROADCAST_RECALL_IN_PROGRESS,
                )
            # a recall rules a retry out: a broadcast that failed before anything went out keeps it
            if (
                (
                    broadcast.recall_requested_at is not None
                    or broadcast.status is BroadcastStatus.FAILED
                )
                and broadcast.channel_message_id is None
                and await self._recipient_repository.count_recallable(data) == 0
            ):
                raise ConflictError(
                    f"Broadcast '{data}' has nothing left to recall",
                    code=ErrorCode.BROADCAST_INVALID_STATUS,
                )
            if now - broadcast.started_at > RECALL_WINDOW:
                raise ValidationError(
                    "Recall window has passed", code=ErrorCode.BROADCAST_RECALL_EXPIRED
                )
            await self._recipient_repository.clear_recall_failures(data)
            await self._broadcast_repository.request_recall(data, now)
            if broadcast.status is BroadcastStatus.SENDING:
                await cancel_sending(self._broadcast_repository, self._recipient_repository, data)
            await self._event_publisher.publish(
                BroadcastChangedEvent(actor=actor, action="recall", broadcast_id=data)
            )
            await self._uow.after_commit(partial(self._recall_dispatch.kiq, broadcast_id=data))
            result = await self._broadcast_repository.get_by_id(data)
            result = result.model_copy(
                update={"recallable_count": await self._recipient_repository.count_recallable(data)}
            )
        logger.info(f"{actor.log} Recalling broadcast '{data}'")
        return result
