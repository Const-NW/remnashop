from loguru import logger

from app.core.enums import BroadcastDelivery, BroadcastStatus
from app.core.exceptions import NotFoundError
from app.core.ports import EventPublisher
from app.core.utils.time import datetime_now
from app.modules.broadcasts.dto import BroadcastDto, BroadcastRecipientError
from app.modules.broadcasts.events import BroadcastCompletedEvent, BroadcastFailedEvent
from app.modules.broadcasts.recipient_repository import BroadcastRecipientRepository
from app.modules.broadcasts.repository import BroadcastRepository


async def complete_broadcast(
    repository: BroadcastRepository,
    recipients: BroadcastRecipientRepository,
    publisher: EventPublisher,
    broadcast: BroadcastDto,
) -> bool:
    """Called by a chain with nothing left to claim. True: it queued emails instead, for the
    email chain to send."""
    # the caller holds the broadcast row lock and has seen it SENDING: one chain completes it
    broadcast_id = broadcast.id
    # rows still leased by a crashed chain: the stall watchdog re-kicks later
    if await recipients.has_pending(broadcast_id):
        return False
    if broadcast.delivery is BroadcastDelivery.TELEGRAM and broadcast.email_fallback:
        # only a refused send tells that the bot can't write to a customer
        queued = await recipients.add_fallback_emails(broadcast_id)
        if queued:
            await repository.add_to_total(broadcast_id, queued)
            logger.info(f"Broadcast '{broadcast_id}' emails {queued} customers Telegram refused")
            return True
    counts = await repository.refresh_counts(broadcast_id)
    await repository.finish(broadcast_id, BroadcastStatus.COMPLETED, datetime_now())
    await publisher.publish(
        BroadcastCompletedEvent(
            broadcast_id=broadcast_id,
            sent=counts.sent_count,
            failed=counts.failed_count,
            blocked=counts.blocked_count,
        )
    )
    logger.info(f"Broadcast '{broadcast_id}' completed")
    return False


async def fail_broadcast(
    repository: BroadcastRepository,
    recipients: BroadcastRecipientRepository,
    publisher: EventPublisher,
    broadcast_id: int,
    error: str,
) -> None:
    try:
        broadcast = await repository.get_by_id_for_update(broadcast_id)
    except NotFoundError:
        return
    if broadcast.status is not BroadcastStatus.SENDING:
        return
    await repository.finish(broadcast_id, BroadcastStatus.FAILED, datetime_now())
    # FAILED, not CANCELED: a retry after fixing the cause resends them
    await recipients.fail_pending(broadcast_id, BroadcastRecipientError.STOPPED)
    await repository.refresh_counts(broadcast_id)
    await publisher.publish(BroadcastFailedEvent(broadcast_id=broadcast_id, error=error))
    logger.warning(f"Broadcast '{broadcast_id}' failed: {error}")
