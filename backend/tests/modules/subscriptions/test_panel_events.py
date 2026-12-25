from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Optional

import pytest
from redis.asyncio import Redis
from remnapy.models.webhook import (
    BillingNodeDto,
    HwidUserDeviceDto,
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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import REDIS_KEY_PREFIX
from app.core.db.models import EventOutboxEntry
from app.core.db.uow import UnitOfWork
from app.core.enums import TrialDeviceAction
from app.core.ports import EventPublisher
from app.modules.blacklist import BlacklistRepository
from app.modules.blacklist.dto import UpdateBlacklistSettingsDto
from app.modules.subscriptions.dto import PublishPanelEventDto
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.usecases import PublishPanelEventUseCase
from app.modules.users.dto import TrialDeviceFilterDto
from app.modules.users.repository import UserRepository
from tests.modules.subscriptions.factories import create_subscription

_RW_ID = 92001
_NOW = datetime(2026, 10, 16, tzinfo=timezone.utc)


def _user(rw_id: int = _RW_ID) -> WebhookUserDto:
    return WebhookUserDto.model_construct(id=rw_id)


def _node(name: str = "nl-1") -> WebhookNodeDto:
    return WebhookNodeDto.model_construct(name=name, last_status_message="timeout")


def _payload(event: str, data: Any, meta: Optional[WebhookMetaDto] = None) -> WebhookPayloadDto:
    return WebhookPayloadDto.model_construct(event=event, timestamp=_NOW, data=data, meta=meta)


def _device(rw_id: int = _RW_ID, seen: datetime = _NOW) -> UserHwidDeviceEventDto:
    device = HwidUserDeviceDto.model_construct(
        hwid="hw-1",
        platform="iOS",
        device_model="iPhone",
        os_version="18",
        request_ip="1.2.3.4",
        created_at=seen,
    )
    return UserHwidDeviceEventDto.model_construct(
        data=type("D", (), {"user": _user(rw_id), "hwid_user_device": device})()
    )


def _torrent() -> TorrentBlockerReportDto:
    report = type(
        "R",
        (),
        {
            "action_report": type(
                "A", (), {"ip": "5.6.7.8", "will_unblock_at": _NOW, "block_duration": 3600.0}
            )(),
            "xray_report": type("X", (), {"destination": "tracker.example:6881"})(),
        },
    )()
    return TorrentBlockerReportDto.model_construct(node=_node(), user=_user(), report=report)


async def _rows(session: AsyncSession) -> list[EventOutboxEntry]:
    return list((await session.execute(select(EventOutboxEntry))).scalars().all())


@pytest.mark.parametrize(
    ("payload", "event_type", "fields"),
    [
        (_payload("user.first_connected", _user()), "SubscriptionFirstConnectedEvent", {}),
        (_payload("user.traffic_reset", _user()), "SubscriptionTrafficResetEvent", {}),
        (_payload("user.revoked", _user()), "SubscriptionRevokedEvent", {}),
        (
            _payload("user.not_connected", _user(), WebhookMetaDto(not_connected_after_hours=24)),
            "SubscriptionNotConnectedEvent",
            {"hours": 24},
        ),
        (
            _payload("user.expiration", _user(), WebhookMetaDto(expiration=24)),
            "SubscriptionExpiredAgoEvent",
            {"hours": 24},
        ),
        (
            _payload("user_hwid_devices.added", _device()),
            "SubscriptionDeviceAddedEvent",
            {"hwid": "hw-1", "platform": "iOS"},
        ),
        (
            _payload("user_hwid_devices.deleted", _device()),
            "SubscriptionDeviceRemovedEvent",
            {"hwid": "hw-1"},
        ),
        (
            _payload("torrent_blocker.report", _torrent()),
            "TorrentBlockerReportEvent",
            {"node_name": "nl-1", "destination": "tracker.example:6881", "block_duration_s": 3600},
        ),
    ],
)
async def test_customer_webhook_publishes_for_the_owner(
    session: AsyncSession,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    redis: Redis,
    payload: WebhookPayloadDto,
    event_type: str,
    fields: dict[str, Any],
) -> None:
    subscription = await create_subscription(
        subscription_repository, user_repository, telegram_id=_RW_ID, remnawave_user_id=_RW_ID
    )
    use_case = PublishPanelEventUseCase(
        subscription_repository,
        user_repository,
        uow,
        event_publisher,
        redis,
        BlacklistRepository(session),
    )

    await use_case.system(PublishPanelEventDto(payload=payload))

    rows = await _rows(session)
    assert [row.event_type for row in rows] == [event_type]
    assert rows[0].payload["user"]["id"] == subscription.user_id
    assert rows[0].payload["subscription_id"] == subscription.id
    for key, value in fields.items():
        assert rows[0].payload[key] == value


@pytest.mark.parametrize(
    ("payload", "event_type"),
    [
        (_payload("node.connection_lost", _node()), "NodeConnectionLostEvent"),
        (_payload("node.connection_restored", _node()), "NodeConnectionRestoredEvent"),
        (_payload("node.traffic_notify", _node()), "NodeTrafficReachedEvent"),
        (_payload("service.panel_started", {}), "PanelStartedEvent"),
        (
            _payload(
                "service.login_attempt_failed",
                LoginAttemptDto.model_construct(
                    username="root", ip="9.9.9.9", user_agent="curl", password="hunter2"
                ),
            ),
            "PanelLoginFailedEvent",
        ),
        (
            _payload(
                "crm.infra_billing_node_payment_in_7_days",
                BillingNodeDto.model_construct(
                    provider_name="Hetzner", node_name="de-1", next_billing_at=_NOW, login_url="u"
                ),
            ),
            "NodeBillingDueEvent",
        ),
    ],
)
async def test_infrastructure_webhook_publishes_a_system_event(
    session: AsyncSession,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    redis: Redis,
    payload: WebhookPayloadDto,
    event_type: str,
) -> None:
    use_case = PublishPanelEventUseCase(
        subscription_repository,
        user_repository,
        uow,
        event_publisher,
        redis,
        BlacklistRepository(session),
    )

    await use_case.system(PublishPanelEventDto(payload=payload))

    rows = await _rows(session)
    assert [row.event_type for row in rows] == [event_type]
    assert "password" not in rows[0].payload
    if event_type.startswith("NodeConnection"):
        assert rows[0].occurred_at == _NOW


@pytest.mark.parametrize(
    "payload",
    [
        _payload("user.modified", _user()),
        _payload("user.created", _user()),
        _payload("node.created", _node()),
        _payload("user.expiration", _user(), WebhookMetaDto(expiration=0)),
        _payload("user.not_connected", _user()),  # no threshold to tell the customer
        _payload("user.first_connected", _user(rw_id=92999)),  # no shop subscription
    ],
)
async def test_skipped_webhooks_publish_nothing(
    session: AsyncSession,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    redis: Redis,
    payload: WebhookPayloadDto,
) -> None:
    await create_subscription(
        subscription_repository, user_repository, telegram_id=_RW_ID, remnawave_user_id=_RW_ID
    )
    use_case = PublishPanelEventUseCase(
        subscription_repository,
        user_repository,
        uow,
        event_publisher,
        redis,
        BlacklistRepository(session),
    )

    await use_case.system(PublishPanelEventDto(payload=payload))

    assert await _rows(session) == []


async def test_repeated_torrent_reports_publish_once_per_episode(
    session: AsyncSession,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    redis: Redis,
) -> None:
    subscription = await create_subscription(
        subscription_repository, user_repository, telegram_id=_RW_ID, remnawave_user_id=_RW_ID
    )
    key = f"{REDIS_KEY_PREFIX}torrent_report_seen:{subscription.id}"
    use_case = PublishPanelEventUseCase(
        subscription_repository,
        user_repository,
        uow,
        event_publisher,
        redis,
        BlacklistRepository(session),
    )
    report = PublishPanelEventDto(payload=_payload("torrent_blocker.report", _torrent()))

    for _ in range(3):
        await use_case.system(report)

    assert [row.event_type for row in await _rows(session)] == ["TorrentBlockerReportEvent"]
    # the block in _torrent() already ended: the floor keeps the episode quiet
    assert await redis.ttl(key) > 3500

    await redis.delete(key)
    await use_case.system(report)
    assert len(await _rows(session)) == 2


@pytest.mark.parametrize(
    ("enabled", "trial", "expected", "pause"),
    [
        (False, True, False, False),
        (True, False, False, False),
        (True, True, True, False),
        (True, True, False, True),
    ],
)
async def test_reused_device_blocks_only_the_new_trial_when_enabled(
    session: AsyncSession,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    redis: Redis,
    blacklist_repository: BlacklistRepository,
    enabled: bool,
    trial: bool,
    expected: bool,
    pause: bool,
) -> None:
    earlier = await create_subscription(
        subscription_repository,
        user_repository,
        telegram_id=_RW_ID - 1,
        remnawave_user_id=_RW_ID - 1,
        is_trial=True,
    )
    later = await create_subscription(
        subscription_repository,
        user_repository,
        telegram_id=_RW_ID,
        remnawave_user_id=_RW_ID,
        is_trial=trial,
    )
    await blacklist_repository.update_settings(
        UpdateBlacklistSettingsDto(
            trial_device_block_enabled=enabled,
            trial_device_action=TrialDeviceAction.PAUSE if pause else TrialDeviceAction.NONE,
        )
    )
    use_case = PublishPanelEventUseCase(
        subscription_repository,
        user_repository,
        uow,
        event_publisher,
        redis,
        blacklist_repository,
    )
    for rw_id in (_RW_ID - 1, _RW_ID, _RW_ID):
        device = _device(rw_id, datetime.now(timezone.utc))
        await use_case.system(
            PublishPanelEventDto(payload=_payload("user_hwid_devices.added", device))
        )
    first = await user_repository.find_by_id(earlier.user_id)
    second = await user_repository.find_by_id(later.user_id)
    assert first is not None and not first.is_blocked
    assert second is not None and second.is_blocked is expected
    if trial:
        # Retain the evidence independently of the observation window.
        digest = sha256(b"hw-1").hexdigest()
        await redis.delete(f"{REDIS_KEY_PREFIX}trial_device:{digest}")
        page = await user_repository.trial_device_page(
            TrialDeviceFilterDto(
                exempt=False, pending=not expected, search=None, page=1, page_size=10
            )
        )
        assert page.items[0].id == later.user_id
        assert [peer.id for peer in page.items[0].matches] == [earlier.user_id]
    blocks = [
        r.payload["blocked_user_ids"]
        for r in await _rows(session)
        if r.event_type == "BlacklistReconciledEvent"
    ]
    assert blocks == ([[later.user_id]] if expected or pause else [])


async def test_archive_only_match_never_auto_blocks(
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    event_publisher: EventPublisher,
    redis: Redis,
    blacklist_repository: BlacklistRepository,
) -> None:
    earlier = await create_subscription(
        subscription_repository,
        user_repository,
        telegram_id=_RW_ID - 1,
        remnawave_user_id=_RW_ID - 1,
        is_trial=True,
    )
    await blacklist_repository.update_settings(
        UpdateBlacklistSettingsDto(trial_device_block_enabled=True)
    )
    publish = PublishPanelEventUseCase(
        subscription_repository, user_repository, uow, event_publisher, redis, blacklist_repository
    )
    await publish.system(
        PublishPanelEventDto(payload=_payload("user_hwid_devices.added", _device(_RW_ID - 1)))
    )
    async with uow:
        await subscription_repository.mark_deleted(earlier.id)
        later = await create_subscription(
            subscription_repository,
            user_repository,
            telegram_id=_RW_ID,
            remnawave_user_id=_RW_ID,
            is_trial=True,
        )
    digest = sha256(b"hw-1").hexdigest()
    await redis.delete(f"{REDIS_KEY_PREFIX}trial_device:{digest}")
    await publish.system(
        PublishPanelEventDto(payload=_payload("user_hwid_devices.added", _device()))
    )
    page = await user_repository.trial_device_page(
        TrialDeviceFilterDto(exempt=False, pending=True, search=None, page=1, page_size=10)
    )
    assert [entry.id for entry in page.items] == [later.user_id]
    assert page.items[0].matches[0].id == earlier.user_id
    assert page.items[0].matches[0].trial_deleted
    assert not any(row.event_type == "BlacklistReconciledEvent" for row in await _rows(uow.session))
