from collections.abc import Callable
from datetime import datetime, timezone
from hashlib import sha256
from typing import Final, Optional

from loguru import logger
from redis.asyncio import Redis
from redis.exceptions import RedisError
from remnapy.models.webhook import (
    BillingNodeDto,
    LoginAttemptDto,
    TorrentBlockerReportDto,
    UserHwidDeviceEventDto,
    WebhookMetaDto,
    WebhookNodeDto,
    WebhookPayloadDto,
)
from remnapy.models.webhook import (
    UserDto as WebhookUserDto,
)

from app.core.actor import Actor
from app.core.constants import REDIS_KEY_PREFIX, TTL_1H, TTL_30D
from app.core.db.uow import UnitOfWork
from app.core.enums import Role, SubscriptionStatus, TrialDeviceAction
from app.core.events import BaseEvent
from app.core.ports import EventPublisher
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.blacklist import BlacklistReconciledEvent, BlacklistRepository
from app.modules.subscriptions.dto import PublishPanelEventDto
from app.modules.subscriptions.events import (
    NodeBillingDueEvent,
    NodeConnectionLostEvent,
    NodeConnectionRestoredEvent,
    NodeTrafficReachedEvent,
    PanelLoginFailedEvent,
    PanelLoginSucceededEvent,
    PanelStartedEvent,
    SubscriptionDeviceAddedEvent,
    SubscriptionDeviceRemovedEvent,
    SubscriptionExpiredAgoEvent,
    SubscriptionExpiredEvent,
    SubscriptionExpiringEvent,
    SubscriptionFirstConnectedEvent,
    SubscriptionNotConnectedEvent,
    SubscriptionRevokedEvent,
    SubscriptionTrafficLimitedEvent,
    SubscriptionTrafficResetEvent,
    SubscriptionTrafficThresholdEvent,
    TorrentBlockerReportEvent,
)
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.users import UserDto, UserRepository

# events whose only payload is the subscription; user.created/modified/deleted
# are echoes of our own panel calls and stay out
_PLAIN_USER_EVENTS: Final[dict[str, Callable[..., BaseEvent]]] = {
    "user.expired": SubscriptionExpiredEvent,
    "user.limited": SubscriptionTrafficLimitedEvent,
    "user.first_connected": SubscriptionFirstConnectedEvent,
    "user.traffic_reset": SubscriptionTrafficResetEvent,
    "user.revoked": SubscriptionRevokedEvent,
}
_MUTED_IN_GRACE: Final[frozenset[str]] = frozenset({"user.expiration", "user.limited"})
# the node reports every blocked connection; one log row per episode
_TORRENT_SEEN_KEY: Final[str] = f"{REDIS_KEY_PREFIX}torrent_report_seen"
_TORRENT_QUIET_MIN_S: Final[int] = TTL_1H
_NODE_EVENTS: Final[dict[str, Callable[..., BaseEvent]]] = {
    "node.connection_restored": NodeConnectionRestoredEvent,
    "node.traffic_notify": NodeTrafficReachedEvent,
}


def _remnawave_user_id(payload: WebhookPayloadDto) -> Optional[int]:
    data = payload.data
    if isinstance(data, WebhookUserDto):
        return data.id
    if isinstance(data, (UserHwidDeviceEventDto, TorrentBlockerReportDto)):
        return data.user.id
    return None


def _system_event(payload: WebhookPayloadDto) -> Optional[BaseEvent]:
    event, data = payload.event, payload.data
    if isinstance(data, WebhookNodeDto):
        # the panel's time, not the worker's: the dashboard dates an outage by it
        at = payload.timestamp
        if event == "node.connection_lost":
            return NodeConnectionLostEvent(
                node_name=data.name, message=data.last_status_message, occurred_at=at
            )
        factory = _NODE_EVENTS.get(event)
        return factory(node_name=data.name, occurred_at=at) if factory else None
    if isinstance(data, LoginAttemptDto):
        # the attempted password is in the payload and never leaves this function
        login_event = (
            PanelLoginSucceededEvent
            if event == "service.login_attempt_success"
            else PanelLoginFailedEvent
        )
        return login_event(username=data.username, user_agent=data.user_agent, ip_address=data.ip)
    if isinstance(data, BillingNodeDto):
        return NodeBillingDueEvent(
            provider=data.provider_name,
            node_name=data.node_name,
            next_billing_at=data.next_billing_at.isoformat(),
        )
    if event == "service.panel_started":
        return PanelStartedEvent()
    return None


def _expiration_event(
    meta: Optional[WebhookMetaDto], owner: UserDto, subscription_id: int
) -> Optional[BaseEvent]:
    hours = meta.expiration if meta else None
    if not hours:
        # 0 is the moment of expiry, which user.expired already reports
        return None
    # the panel sends hours since expiry: negative = still ahead
    if hours < 0:
        return SubscriptionExpiringEvent(user=owner, subscription_id=subscription_id, hours=-hours)
    return SubscriptionExpiredAgoEvent(user=owner, subscription_id=subscription_id, hours=hours)


def _traffic_threshold_event(
    data: object, owner: UserDto, subscription_id: int
) -> Optional[BaseEvent]:
    percent = 0
    if isinstance(data, WebhookUserDto):
        # a limited subscription already got "traffic used up": nothing left to warn about
        if data.status == SubscriptionStatus.LIMITED:
            return None
        percent = data.last_triggered_threshold
    return SubscriptionTrafficThresholdEvent(
        user=owner, subscription_id=subscription_id, percent=percent
    )


def _user_event(
    payload: WebhookPayloadDto, owner: UserDto, subscription_id: int, *, is_trial: bool
) -> Optional[BaseEvent]:
    event, data, meta = payload.event, payload.data, payload.meta
    if event == "user.expiration":
        return _expiration_event(meta, owner, subscription_id)
    if event == "user.not_connected":
        hours = meta.not_connected_after_hours if meta else None
        if not hours:
            return None
        return SubscriptionNotConnectedEvent(
            user=owner, subscription_id=subscription_id, hours=hours
        )
    if event == "user.bandwidth_usage_threshold_reached":
        return _traffic_threshold_event(data, owner, subscription_id)
    plain = _PLAIN_USER_EVENTS.get(event)
    if plain is not None:
        return plain(user=owner, subscription_id=subscription_id)
    if isinstance(data, UserHwidDeviceEventDto):
        device = data.hwid_user_device
        device_event = (
            SubscriptionDeviceAddedEvent
            if event == "user_hwid_devices.added"
            else SubscriptionDeviceRemovedEvent
        )
        return device_event(
            user=owner,
            subscription_id=subscription_id,
            hwid=device.hwid,
            platform=device.platform,
            device_model=device.device_model,
            os_version=device.os_version,
            device_created_at=device.created_at.isoformat(),
            is_trial=is_trial,
            occurred_at=payload.timestamp,
            ip_address=device.request_ip,
        )
    if isinstance(data, TorrentBlockerReportDto):
        action = data.report.action_report
        return TorrentBlockerReportEvent(
            user=owner,
            subscription_id=subscription_id,
            node_name=data.node.name,
            destination=data.report.xray_report.destination,
            blocked_until=action.will_unblock_at.isoformat(),
            block_duration_s=round(action.block_duration),
            ip_address=action.ip,
        )
    return None


async def observe_trial_device(
    redis: Redis, hwid: str, user_id: int, subscription_id: int
) -> list[int]:
    """Only a newly observed owner with an older trial on record is a candidate."""
    if not hwid.strip():
        return []
    digest = sha256(hwid.encode()).hexdigest()
    key = f"{REDIS_KEY_PREFIX}trial_device:{digest}"
    # One transaction handles simultaneous adds and webhook retries. A fixed
    # window bounds retention even when a shared device keeps reappearing.
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(key, {str(user_id): subscription_id}, nx=True)
        pipe.zrange(key, 0, -1, withscores=True)
        pipe.expire(key, TTL_30D, nx=True)
        added, bindings, _ = await pipe.execute()
    if not added or not bindings or bindings[0][1] >= subscription_id:
        return []
    return [int(member) for member, _ in bindings if int(member) != user_id]


class PublishPanelEventUseCase(UseCase[PublishPanelEventDto, None]):
    # system-only: called from the Remnawave webhook handler
    required_permission = None

    def __init__(
        self,
        subscription_repository: SubscriptionRepository,
        user_repository: UserRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
        redis: Redis,
        blacklist_repository: BlacklistRepository,
    ) -> None:
        self._subscription_repository = subscription_repository
        self._user_repository = user_repository
        self._uow = uow
        self._event_publisher = event_publisher
        self._redis = redis
        self._blacklist_repository = blacklist_repository

    async def _execute(self, actor: Actor, data: PublishPanelEventDto) -> None:
        payload = data.payload
        system_event = _system_event(payload)
        if system_event is not None:
            async with self._uow:
                await self._event_publisher.publish(system_event)
            return

        remnawave_user_id = _remnawave_user_id(payload)
        if remnawave_user_id is None:
            return
        async with self._uow:
            subscription = await self._subscription_repository.find_by_remnawave_user_id(
                remnawave_user_id
            )
            if subscription is None or subscription.status is SubscriptionStatus.DELETED:
                return
            # the panel counts these from the grace end, and grace traffic runs out by design
            if subscription.grace_until is not None and payload.event in _MUTED_IN_GRACE:
                return
            owner = await self._user_repository.find_by_id(subscription.user_id)
            if owner is None:
                return
            event = _user_event(payload, owner, subscription.id, is_trial=subscription.is_trial)
            if event is None:
                return
            if isinstance(event, TorrentBlockerReportEvent) and not await self._first_report(event):
                return
            await self._event_publisher.publish(event)

        # Observe only committed adds. A shared device is a review signal.
        if (
            subscription.is_trial
            and isinstance(event, SubscriptionDeviceAddedEvent)
            and event.device_created_at is not None
            and owner.role is Role.USER
            and not owner.is_review_account
            and not owner.trial_device_exempt
        ):
            observed = datetime.fromisoformat(event.device_created_at)
            await self._check_trial_device(
                event.hwid,
                subscription.user_id,
                subscription.id,
                observed if observed.tzinfo else observed.replace(tzinfo=timezone.utc),
            )

    async def _check_trial_device(
        self, hwid: str, user_id: int, subscription_id: int, observed: datetime
    ) -> None:
        if not hwid.strip():
            return
        digest = sha256(hwid.encode()).digest()
        async with self._uow:
            observations = await self._user_repository.remember_trial_devices(
                {digest: {user_id: subscription_id}}
            )
        history = observations.get(digest, {})
        try:
            recent = await observe_trial_device(self._redis, hwid, user_id, subscription_id)
        except RedisError:
            logger.warning("Trial device window unavailable for subscription {}", subscription_id)
            recent = []
        owners = sorted(uid for uid in history if uid != user_id)
        if not any(history[uid] < subscription_id for uid in owners):
            return
        # Durable evidence alone never extends the automatic enforcement window.
        if not any(uid in history and history[uid] < subscription_id for uid in recent):
            async with self._uow:
                await self._user_repository.queue_trial_matches(
                    {user_id: (subscription_id, set(owners))}
                )
            return
        if owners:
            logger.warning(
                "Trial device shared by {} accounts in the current window (subscription {})",
                len(owners) + 1,
                subscription_id,
            )

            await self._review_trial_owner(user_id, subscription_id, owners, observed)

    async def _review_trial_owner(
        self, user_id: int, subscription_id: int, owners: list[int], observed: datetime
    ) -> None:
        # A delayed webhook may now refer to an upgraded or transferred subscription.
        async with self._uow:
            settings = await self._blacklist_repository.get_settings()
            automatic = (
                settings.trial_device_block_enabled
                and settings.updated_at is not None
                and observed >= settings.updated_at
            )
            owner = await self._user_repository.find_live_for_update(user_id)
            if (
                owner is None
                or owner.role is not Role.USER
                or owner.is_blocked
                or owner.trial_device_exempt
                or owner.is_review_account
            ):
                return
            live = await self._subscription_repository.get_live_by_user_for_update(user_id)
            if len(live) != 1:
                return
            trial = live[0]
            if (
                trial.id != subscription_id
                or not trial.is_trial
                or trial.status is not SubscriptionStatus.ACTIVE
                or trial.expire_at <= datetime_now()
                or await self._subscription_repository.has_paid_subscription(user_id)
            ):
                return
            # Scope the block to this account. Never blacklist a shared HWID or
            # add identity-wide entries based on a client-supplied identifier.
            await self._user_repository.set_blocked(
                user_id,
                automatic and settings.trial_device_action is not TrialDeviceAction.PAUSE,
                trial_device_block_id=subscription_id,
                trial_device_matches=owners,
            )
            if not automatic:
                return
            await self._event_publisher.publish(
                BlacklistReconciledEvent(
                    blocked_user_ids=[user_id],
                    trial_subscription_id=subscription_id,
                    expected_action=settings.trial_device_action,
                )
            )

    async def _first_report(self, event: TorrentBlockerReportEvent) -> bool:
        # quiet until the block ends, at least an hour: a short block re-fires every few minutes
        left = (datetime.fromisoformat(event.blocked_until) - datetime_now()).total_seconds()
        quiet_s = max(_TORRENT_QUIET_MIN_S, round(left))
        key = f"{_TORRENT_SEEN_KEY}:{event.subscription_id}"
        return bool(await self._redis.set(key, "1", nx=True, ex=quiet_s))
