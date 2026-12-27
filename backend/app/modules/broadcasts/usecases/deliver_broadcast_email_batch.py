import asyncio
import contextlib
import time
from collections.abc import Callable
from typing import Final, Optional

from loguru import logger
from redis.asyncio import Redis
from redis.asyncio.lock import Lock
from redis.exceptions import LockNotOwnedError

from app.core.actor import Actor
from app.core.config import AppConfig
from app.core.constants import REDIS_KEY_PREFIX
from app.core.db.uow import UnitOfWork
from app.core.enums import BroadcastCategory, BroadcastRecipientStatus, BroadcastStatus
from app.core.exceptions import NotFoundError, ValidationError
from app.core.ports import EventPublisher
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.broadcasts.completion import complete_broadcast, fail_broadcast
from app.modules.broadcasts.dispatch import DeliverBroadcastEmailDispatch
from app.modules.broadcasts.dto import (
    BroadcastRecipientError,
    PendingEmailRecipientDto,
)
from app.modules.broadcasts.email_assets import (
    OutgoingEmailComposer,
    cabinet_unsubscribe_links,
    load_email_images,
    load_email_logo,
    load_email_parts,
)
from app.modules.broadcasts.metrics import BROADCAST_EMAILS
from app.modules.broadcasts.pacing import (
    CLAIM_LEASE,
    EMAIL_BATCH_WINDOW_S,
    GROUP_SIZE,
    MAX_ATTEMPTS,
)
from app.modules.broadcasts.recipient_repository import BroadcastRecipientRepository
from app.modules.broadcasts.referral import cabinet_links_allowed, referral_link_bases
from app.modules.broadcasts.repository import BroadcastRepository
from app.modules.email import (
    SMTP_PAUSE_SECONDS,
    EmailDeliveryDto,
    EmailOutcome,
    EmailSendError,
    OutgoingEmailDto,
    SmtpBatchSender,
    clear_smtp_failure,
    record_smtp_failure,
    smtp_pause_key,
)
from app.modules.promocodes import PromocodeRepository
from app.modules.referrals import ReferralRepository
from app.modules.settings import (
    GetPublicAppearanceImageUseCase,
    SettingsRepository,
    SmtpProfileDto,
)
from app.modules.translations import TranslationRepository
from app.modules.users import UserRepository

_NOT_CONFIGURED: Final[str] = "SMTP is not configured"
_AUTH_FAILED: Final[str] = "SMTP authentication failed"
_IMAGE_MISSING: Final[str] = "Email image is missing"


class DeliverBroadcastEmailBatchUseCase(UseCase[int, None]):
    required_permission = None

    def __init__(
        self,
        broadcast_repository: BroadcastRepository,
        recipient_repository: BroadcastRecipientRepository,
        settings_repository: SettingsRepository,
        promocode_repository: PromocodeRepository,
        referral_repository: ReferralRepository,
        translation_repository: TranslationRepository,
        user_repository: UserRepository,
        get_public_appearance_image_use_case: GetPublicAppearanceImageUseCase,
        batch_sender: SmtpBatchSender,
        config: AppConfig,
        email_dispatch: DeliverBroadcastEmailDispatch,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
        redis: Redis,
    ) -> None:
        self._broadcast_repository = broadcast_repository
        self._recipient_repository = recipient_repository
        self._settings_repository = settings_repository
        self._promocode_repository = promocode_repository
        self._referral_repository = referral_repository
        self._translation_repository = translation_repository
        self._user_repository = user_repository
        self._get_public_appearance_image_use_case = get_public_appearance_image_use_case
        self._batch_sender = batch_sender
        self._config = config
        self._email_dispatch = email_dispatch
        self._uow = uow
        self._event_publisher = event_publisher
        self._redis = redis

    async def _execute(self, actor: Actor, data: int) -> None:
        # one email chain per broadcast, independent of the telegram one
        lock = self._redis.lock(
            f"{REDIS_KEY_PREFIX}broadcast_deliver_email:{data}",
            timeout=CLAIM_LEASE.total_seconds(),
        )
        if not await lock.acquire(blocking=False):
            return
        started = time.monotonic()
        try:
            chain = await self._deliver(data, lock)
            if chain:
                # held through the sleep: a tick or retry kick meanwhile is a no-op
                await lock.reacquire()
                # paces batches to the server's rate_per_minute; the worker waits, not the queue
                await asyncio.sleep(max(0.0, EMAIL_BATCH_WINDOW_S - (time.monotonic() - started)))
                chain = await self._still_sending(data)
        finally:
            with contextlib.suppress(LockNotOwnedError):
                await lock.release()
        if chain:
            await self._email_dispatch.kiq(broadcast_id=data)

    async def _deliver(self, data: int, lock: Lock) -> bool:
        # True: more to send (or SMTP paused), kick the next batch after the window
        async with self._uow:
            try:
                broadcast = await self._broadcast_repository.get_by_id_for_update(data)
            except NotFoundError:
                return False
            if broadcast.status is not BroadcastStatus.SENDING or not broadcast.sends_email:
                return False
            settings = await self._settings_repository.get_email_settings()
            profile = settings.profile(bulk=True)
            if not profile.is_configured:
                await fail_broadcast(
                    self._broadcast_repository,
                    self._recipient_repository,
                    self._event_publisher,
                    data,
                    _NOT_CONFIGURED,
                )
                return False
            if await self._redis.exists(smtp_pause_key(bulk=profile.is_bulk)):
                # heartbeat: a long pause is not a stall
                await self._broadcast_repository.touch(data)
                return True
            pending = await self._recipient_repository.claim_pending_email(
                data,
                profile.rate_per_minute,
                CLAIM_LEASE,
                marketing=broadcast.category is BroadcastCategory.MARKETING,
            )
            if not pending:
                return await complete_broadcast(
                    self._broadcast_repository,
                    self._recipient_repository,
                    self._event_publisher,
                    broadcast,
                )
            contexts = await self._recipient_repository.recipient_contexts(
                [p.user_id for p in pending]
            )
            parts = await load_email_parts(
                broadcast,
                sorted({c.language for c in contexts.values()} | {broadcast.default_locale}),
                broadcast_repository=self._broadcast_repository,
                settings_repository=self._settings_repository,
                promocode_repository=self._promocode_repository,
                translation_repository=self._translation_repository,
            )
            cabinet_allowed = await cabinet_links_allowed(
                broadcast, self._referral_repository, self._settings_repository
            )
            bot = await self._settings_repository.get_bot_settings()

        try:
            images = await load_email_images(self._config.media_dir, parts)
        except ValidationError:
            async with self._uow:
                await fail_broadcast(
                    self._broadcast_repository,
                    self._recipient_repository,
                    self._event_publisher,
                    data,
                    _IMAGE_MISSING,
                )
            return False
        brand, logo = await load_email_logo(self._get_public_appearance_image_use_case, parts.brand)
        composer = OutgoingEmailComposer(
            parts,
            images=images,
            brand=brand,
            logo=logo,
            unsubscribe=cabinet_unsubscribe_links(self._config),
            referral_bases=await referral_link_bases(
                cabinet_allowed, bot, self._config.cabinet.url
            ),
        )

        def compose(recipient: PendingEmailRecipientDto) -> Optional[OutgoingEmailDto]:
            context = contexts.get(recipient.user_id)
            if context is None:
                # the user is gone
                return None
            return composer.compose(recipient.email, context, datetime_now())

        return await self._send_batch(data, lock, profile, list(pending), compose)

    async def _send_batch(
        self,
        broadcast_id: int,
        lock: Lock,
        profile: SmtpProfileDto,
        queue: list[PendingEmailRecipientDto],
        compose: Callable[[PendingEmailRecipientDto], Optional[OutgoingEmailDto]],
    ) -> bool:
        # sent but not yet recorded; written a group at a time
        unrecorded: list[tuple[PendingEmailRecipientDto, Optional[EmailDeliveryDto]]] = []
        try:
            async with self._batch_sender.open(profile) as batch:
                while queue:
                    # popped only once sent: a dropped connection releases it with the rest
                    email = compose(queue[0])
                    result = None if email is None else await batch.send(email)
                    unrecorded.append((queue.pop(0), result))
                    if len(unrecorded) < GROUP_SIZE and queue:
                        continue
                    await self._record(broadcast_id, unrecorded)
                    unrecorded = []
                    await lock.reacquire()
                    if not await self._still_sending(broadcast_id):
                        await self._release(queue)
                        return False
        except EmailSendError as error:
            # letters that went out before the failure are recorded first, so
            # failing or releasing the rest can't touch them
            await self._record(broadcast_id, unrecorded)
            await record_smtp_failure(self._redis, bulk=profile.is_bulk, at=datetime_now())
            if error.auth:
                async with self._uow:
                    # fail_pending also fails the rows this batch still holds
                    await fail_broadcast(
                        self._broadcast_repository,
                        self._recipient_repository,
                        self._event_publisher,
                        broadcast_id,
                        _AUTH_FAILED,
                    )
                return False
            if not error.connection:
                raise
            await self._redis.set(smtp_pause_key(bulk=profile.is_bulk), "1", ex=SMTP_PAUSE_SECONDS)
            async with self._uow:
                # heartbeat: a long pause is not a stall
                await self._broadcast_repository.touch(broadcast_id)
                await self._recipient_repository.release_claims([r.id for r in queue])
            logger.warning(f"Broadcast '{broadcast_id}' email paused: {error}")
            return True

        await clear_smtp_failure(self._redis, bulk=profile.is_bulk)
        async with self._uow:
            await self._broadcast_repository.refresh_counts(broadcast_id)
        return True

    async def _record(
        self,
        broadcast_id: int,
        results: list[tuple[PendingEmailRecipientDto, Optional[EmailDeliveryDto]]],
    ) -> None:
        if not results:
            return
        async with self._uow:
            # broadcast row before recipient rows, the order cancel takes them in
            await self._broadcast_repository.touch(broadcast_id)
            metrics = [await self._record_one(recipient, result) for recipient, result in results]
        for metric in metrics:
            if metric is not None:
                BROADCAST_EMAILS.labels(result=metric).inc()

    async def _record_one(
        self, recipient: PendingEmailRecipientDto, result: Optional[EmailDeliveryDto]
    ) -> Optional[str]:
        # None result: the user is gone; returns the metric label, if any
        if result is None:
            await self._recipient_repository.mark_recipient(
                recipient.id,
                BroadcastRecipientStatus.FAILED,
                error=BroadcastRecipientError.USER_GONE,
            )
            return "failed"
        if result.outcome is EmailOutcome.SENT:
            await self._recipient_repository.mark_recipient(
                recipient.id, BroadcastRecipientStatus.SENT
            )
            return "sent"
        if result.outcome is EmailOutcome.REFUSED:
            await self._recipient_repository.mark_recipient(
                recipient.id,
                BroadcastRecipientStatus.FAILED,
                error=BroadcastRecipientError.UNDELIVERABLE,
            )
            await self._user_repository.set_email_undeliverable(recipient.user_id, datetime_now())
            return "undeliverable"
        await self._recipient_repository.bump_attempt(
            recipient.id, MAX_ATTEMPTS, result.error or BroadcastRecipientError.NO_DETAILS
        )
        # counted once, by the bump that gives up on the row
        return "failed" if recipient.attempts + 1 >= MAX_ATTEMPTS else None

    async def _release(self, rows: list[PendingEmailRecipientDto]) -> None:
        if not rows:
            return
        async with self._uow:
            await self._recipient_repository.release_claims([r.id for r in rows])

    async def _still_sending(self, broadcast_id: int) -> bool:
        async with self._uow:
            broadcast = await self._broadcast_repository.find_by_id(broadcast_id)
        if broadcast is None:
            return False
        if broadcast.status is BroadcastStatus.SENDING:
            return True
        async with self._uow:
            await self._broadcast_repository.refresh_counts(broadcast_id)
        return False
