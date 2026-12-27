from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Optional
from unittest.mock import patch

import httpx
import pytest
from dishka import AsyncContainer, Provider, Scope, provide
from remnapy import RemnawaveSDK
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import AppConfig
from app.core.db.models import EventOutboxEntry, Subscription, User
from app.core.db.uow import UnitOfWork
from app.core.enums import Role, SubscriptionStatus, TrialDeviceAction
from app.core.exceptions import ConflictError, PermissionDeniedError
from app.core.utils.time import datetime_now
from app.modules.antifraud.dto import (
    AntifraudAction,
    AntifraudDecision,
    AntifraudFailure,
    AntifraudSettingsDto,
    AntifraudStatus,
    ListAntifraudIncidentsDto,
    RecordTrialDeviceDto,
    ReviewAntifraudIncidentDto,
    TrialDeviceDto,
)
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.antifraud.usecases import (
    ApplyAntifraudActionUseCase,
    DetectRepeatedTrialsUseCase,
    RecordTrialDeviceUseCase,
    ReviewAntifraudIncidentUseCase,
    RunAntifraudScanUseCase,
    ScanTrialDevicesUseCase,
)
from app.modules.blacklist import BlacklistRepository
from app.modules.blacklist.dto import UpdateBlacklistSettingsDto
from app.modules.subscriptions import (
    BlockTrialDeviceDto,
    BlockTrialDeviceUseCase,
    SubscriptionRepository,
)
from app.modules.subscriptions.dto import CreateSubscriptionDto, SubscriptionDto
from app.modules.users import CreateUserDto, UserDto, UserRepository
from tests.fakes.container import make_test_container
from tests.fakes.remnawave import (
    FakeHwidStore,
    FakeUserStore,
    _user_payload,
    make_fake_remnawave_transport,
)
from tests.modules.broadcasts.factories import add_paid_transaction
from tests.modules.subscriptions.factories import create_subscription, make_plan_snapshot

_HWID = "known-device-1234"


class _PanelProvider(Provider):
    scope = Scope.APP

    def __init__(self, sdk: RemnawaveSDK) -> None:
        super().__init__()
        self._sdk = sdk

    @provide
    def panel(self) -> RemnawaveSDK:
        return self._sdk


@pytest.fixture
async def scope(
    session: AsyncSession, config: AppConfig, remnawave_sdk: RemnawaveSDK
) -> AsyncIterator[AsyncContainer]:
    container = make_test_container(session, config, _PanelProvider(remnawave_sdk))
    try:
        async with container() as request:
            yield request
    finally:
        await container.close()


async def _trials(
    scope: AsyncContainer,
    *,
    action: Optional[AntifraudAction] = AntifraudAction.OBSERVE,
    first_is_trial: bool = True,
    observe_devices: bool = True,
) -> tuple[SubscriptionDto, SubscriptionDto]:
    repository = await scope.get(AntifraudRepository)
    subscriptions = await scope.get(SubscriptionRepository)
    users = await scope.get(UserRepository)
    record = await scope.get(RecordTrialDeviceUseCase)
    async with await scope.get(UnitOfWork):
        if action is not None:
            await repository.save_settings(AntifraudSettingsDto(enabled=True, action=action))
        first = await create_subscription(
            subscriptions,
            users,
            telegram_id=30001,
            remnawave_user_id=301,
            status=SubscriptionStatus.EXPIRED,
            is_trial=first_is_trial,
            expire_at=datetime_now() - timedelta(days=1),
        )
        repeat = await create_subscription(
            subscriptions,
            users,
            telegram_id=30002,
            remnawave_user_id=302,
            is_trial=True,
        )
    if observe_devices:
        now = datetime_now()
        # A webhook for the later trial can arrive before the initial backfill completes.
        for trial, seen_at in ((repeat, now), (first, now - timedelta(days=2)), (repeat, now)):
            await record.system(
                RecordTrialDeviceDto(subscription_id=trial.id, hwid=_HWID, first_seen_at=seen_at)
            )
    return first, repeat


async def _event_types(session: AsyncSession) -> list[str]:
    return list(
        await session.scalars(select(EventOutboxEntry.event_type).order_by(EventOutboxEntry.id))
    )


async def test_repeated_trial_keeps_history_and_creates_one_open_incident(
    scope: AsyncContainer, session: AsyncSession
) -> None:
    first, repeat = await _trials(scope)
    detect = await scope.get(DetectRepeatedTrialsUseCase)
    await detect.system()
    await detect.system()
    incidents, total = await (await scope.get(AntifraudRepository)).list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=20, status=AntifraudStatus.OPEN)
    )
    assert total == 1
    (incident,) = incidents
    assert (incident.previous_subscription_id, incident.subscription_id) == (first.id, repeat.id)
    assert incident.user_id == repeat.user_id
    assert incident.previous_user_id == first.user_id
    assert incident.previous_seen_at < incident.first_seen_at
    assert _HWID not in incident.fingerprint
    assert await _event_types(session) == ["AntifraudIncidentDetectedEvent"]


@pytest.mark.parametrize(("enabled", "first_is_trial"), [(False, True), (True, False)])
async def test_disabled_feature_and_prior_paid_devices_do_not_create_incidents(
    scope: AsyncContainer, session: AsyncSession, enabled: bool, first_is_trial: bool
) -> None:
    await _trials(
        scope, action=AntifraudAction.OBSERVE if enabled else None, first_is_trial=first_is_trial
    )
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    assert await _event_types(session) == []


@pytest.mark.parametrize("action", [AntifraudAction.BLOCK_ACCOUNT, AntifraudAction.DISABLE_TRIAL])
async def test_automatic_action_applies_only_to_the_repeat_and_publishes_one_notice(
    scope: AsyncContainer,
    session: AsyncSession,
    remnawave_store: FakeUserStore,
    action: AntifraudAction,
) -> None:
    first, repeat = await _trials(scope, action=action)
    for trial in (first, repeat):
        remnawave_store[trial.remnawave_user_id] = _user_payload(
            user_id=trial.remnawave_user_id,
            username=f"user-{trial.id}",
            expire_at=trial.expire_at,
        )

    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident_id,) = await repository.list_pending_actions(datetime_now(), 10)
    apply = await scope.get(ApplyAntifraudActionUseCase)
    await apply.system(incident_id)
    await apply.system(incident_id)

    incident = await repository.get_by_id(incident_id)
    assert incident.status is AntifraudStatus.CONFIRMED
    assert incident.action is action and incident.automatic
    events = await _event_types(session)
    assert events.count("AntifraudPenaltyAppliedEvent") == 1
    users = await scope.get(UserRepository)
    earlier_user = await users.find_by_id(first.user_id)
    target_user = await users.find_by_id(repeat.user_id)
    assert earlier_user is not None and not earlier_user.is_blocked
    assert target_user is not None
    assert target_user.is_blocked == (action is AntifraudAction.BLOCK_ACCOUNT)
    assert remnawave_store[first.remnawave_user_id]["status"] == "ACTIVE"
    subscriptions = await scope.get(SubscriptionRepository)
    updated = await subscriptions.get_by_id(repeat.id)
    if action is AntifraudAction.DISABLE_TRIAL:
        assert remnawave_store[repeat.remnawave_user_id]["status"] == "DISABLED"
        assert updated.status is SubscriptionStatus.DISABLED
        assert updated.admin_hold is not None
        assert updated.admin_hold.trial_only and len(updated.switch_offs) == 1
    else:
        assert updated.status is SubscriptionStatus.ACTIVE
        blacklist = await scope.get(BlacklistRepository)
        assert (await blacklist.get_blacklist()).telegram_ids == []


async def test_payment_before_fulfilment_prevents_automatic_action(
    scope: AsyncContainer, session: AsyncSession
) -> None:
    _, repeat = await _trials(scope, action=AntifraudAction.BLOCK_ACCOUNT)
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident_id,) = await repository.list_pending_actions(datetime_now(), 10)
    async with await scope.get(UnitOfWork):
        await add_paid_transaction(session, repeat.user_id)
    await (await scope.get(ApplyAntifraudActionUseCase)).system(incident_id)
    assert (await repository.get_by_id(incident_id)).status is AntifraudStatus.OPEN
    user = await (await scope.get(UserRepository)).find_by_id(repeat.user_id)
    assert user and not user.is_blocked


async def test_no_action_if_trial_converts_to_paid_before_enforcement(
    scope: AsyncContainer, session: AsyncSession, remnawave_store: FakeUserStore
) -> None:
    _, trial = await _trials(scope, action=AntifraudAction.DISABLE_TRIAL)
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident_id,) = await repository.list_pending_actions(datetime_now(), 10)
    subscriptions = await scope.get(SubscriptionRepository)
    remnawave_store[trial.remnawave_user_id] = _user_payload(
        user_id=trial.remnawave_user_id,
        username="paid",
        expire_at=trial.expire_at,
    )
    async with await scope.get(UnitOfWork):
        await subscriptions.mark_deleted(trial.id)
        await subscriptions.create(
            CreateSubscriptionDto(
                user_id=trial.user_id,
                remnawave_user_id=trial.remnawave_user_id,
                status=SubscriptionStatus.ACTIVE,
                is_trial=False,
                traffic_limit=100,
                device_limit=3,
                expire_at=trial.expire_at,
                url=trial.url,
                plan_snapshot=make_plan_snapshot(),
            )
        )
    await (await scope.get(ApplyAntifraudActionUseCase)).system(incident_id)
    incident = await repository.get_by_id(incident_id)
    assert incident.status is AntifraudStatus.OPEN
    assert incident.failure is AntifraudFailure.TARGET_CHANGED
    assert remnawave_store[trial.remnawave_user_id]["status"] == "ACTIVE"
    assert "AntifraudPenaltyAppliedEvent" not in await _event_types(session)


async def test_failed_panel_action_returns_to_review_without_notifying_customer(
    scope: AsyncContainer, session: AsyncSession
) -> None:
    await _trials(scope, action=AntifraudAction.DISABLE_TRIAL)
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident_id,) = await repository.list_pending_actions(datetime_now(), 10)
    await (await scope.get(ApplyAntifraudActionUseCase)).system(incident_id)
    incident = await repository.get_by_id(incident_id)
    assert incident.status is AntifraudStatus.OPEN
    assert incident.failure is AntifraudFailure.ACTION_FAILED
    assert "AntifraudPenaltyAppliedEvent" not in await _event_types(session)


async def _reviewer(scope: AsyncContainer, role: Role) -> UserDto:
    async with await scope.get(UnitOfWork):
        return await (await scope.get(UserRepository)).create(
            CreateUserDto(name="operator", role=role)
        )


async def test_review_permission_and_audited_dismissal(
    scope: AsyncContainer, session: AsyncSession
) -> None:
    await _trials(scope)
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident,), _ = await repository.list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=20, status=None)
    )
    operator = await _reviewer(scope, Role.ADMIN)
    review = await scope.get(ReviewAntifraudIncidentUseCase)
    with pytest.raises(PermissionDeniedError):
        await review(
            operator,
            ReviewAntifraudIncidentDto(
                incident_id=incident.id,
                decision=AntifraudDecision.BLOCK_ACCOUNT,
                note=None,
            ),
        )
    dismiss = ReviewAntifraudIncidentDto(
        incident_id=incident.id,
        decision=AntifraudDecision.DISMISS,
        note="  Shared device  ",
    )
    resolved = await review(operator, dismiss)
    assert resolved.status is AntifraudStatus.DISMISSED
    assert resolved.reviewed_by_id == operator.id
    assert resolved.review_note == "Shared device"
    users = await scope.get(UserRepository)
    assert incident.user_id and incident.previous_user_id and incident.subscription_id
    async with await scope.get(UnitOfWork):
        await users.queue_trial_matches(
            {incident.user_id: (incident.subscription_id, {incident.previous_user_id})}
        )
    owner = await users.find_by_id(incident.user_id)
    assert owner and owner.trial_device_block_id is None and not owner.is_blocked
    assert (await _event_types(session)).count("AntifraudIncidentReviewedEvent") == 1
    with pytest.raises(ConflictError):
        await review(operator, dismiss)


async def test_panel_reconciliation_seeds_existing_bindings(
    scope: AsyncContainer, session: AsyncSession, remnawave_hwid_store: FakeHwidStore
) -> None:
    first, repeat = await _trials(scope, observe_devices=False)
    now = datetime_now()
    for trial, timestamp in ((first, now - timedelta(days=2)), (repeat, now)):
        remnawave_hwid_store[trial.remnawave_user_id] = [
            {
                "hwid": _HWID,
                "userId": trial.remnawave_user_id,
                "createdAt": timestamp.isoformat(),
                "updatedAt": timestamp.isoformat(),
            }
        ]
    await (await scope.get(ScanTrialDevicesUseCase)).system()
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    assert await _event_types(session) == ["AntifraudIncidentDetectedEvent"]


@pytest.mark.parametrize("action", [None, AntifraudAction.DISABLE_TRIAL])
async def test_manual_scan_reads_every_page_and_deduplicates_incidents(
    scope: AsyncContainer,
    session: AsyncSession,
    remnawave_hwid_store: FakeHwidStore,
    action: Optional[AntifraudAction],
) -> None:
    first, repeat = await _trials(scope, action=action, observe_devices=False)
    now = datetime_now()
    for trial, timestamp in ((first, now - timedelta(days=2)), (repeat, now)):
        remnawave_hwid_store[trial.remnawave_user_id] = [
            {
                "hwid": _HWID,
                "userId": trial.remnawave_user_id,
                "createdAt": timestamp.isoformat(),
                "updatedAt": timestamp.isoformat(),
            }
        ]
    # Keep the older binding and the repeated one on different panel pages.
    for user_id in range(1000, 1500):
        timestamp = (now - timedelta(days=1)).isoformat()
        remnawave_hwid_store[user_id] = [
            {
                "hwid": f"extra-{user_id}",
                "userId": user_id,
                "createdAt": timestamp,
                "updatedAt": timestamp,
            }
        ]

    store = await scope.get(AntifraudScanStore)
    runner = await scope.get(RunAntifraudScanUseCase)
    repository = await scope.get(AntifraudRepository)
    async with await scope.get(UnitOfWork):
        if action is not None:
            await repository.set_scan_offset(500)
    for expected in (1, 0):
        scan_id = await store.claim()
        assert scan_id is not None
        await runner.system(scan_id)
        await runner.system(scan_id)  # a finished job can be delivered again
        result = await store.read()
        assert result.running_id is None and result.last is not None
        assert result.last.id == scan_id and not result.last.failed
        assert (result.last.devices, result.last.incidents) == (502, expected)
        assert (result.last.groups, result.last.added) == (1, expected)

    incidents, total = await repository.list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=20, status=None)
    )
    (incident,) = incidents
    assert total == 1
    assert (incident.previous_subscription_id, incident.subscription_id) == (first.id, repeat.id)
    assert incident.status is AntifraudStatus.OPEN
    assert incident.action is None
    assert await repository.scan_offset() == (0 if action is None else 500)
    owner = await (await scope.get(UserRepository)).find_by_id(repeat.user_id)
    assert owner and owner.trial_device_block_id == repeat.id and not owner.is_blocked
    assert await _event_types(session) == ["AntifraudIncidentDetectedEvent"]


async def test_manual_scan_reports_an_incomplete_panel_page(
    session: AsyncSession, config: AppConfig
) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"response": {"total": 1, "devices": []}})
    )
    async with httpx.AsyncClient(
        transport=transport, base_url="http://fake-panel.test/api"
    ) as client:
        container = make_test_container(
            session, config, _PanelProvider(RemnawaveSDK(client=client))
        )
        try:
            async with container() as worker:
                store = await worker.get(AntifraudScanStore)
                scan_id = await store.claim()
                assert scan_id is not None
                await (await worker.get(RunAntifraudScanUseCase)).system(scan_id)
                status = await store.read()
                assert status.running_id is None and status.last is not None
                assert status.last.id == scan_id and status.last.failed
                assert await store.claim() is not None
        finally:
            await container.close()


async def test_manual_restriction_still_runs_when_auto_enforcement_is_off(
    scope: AsyncContainer,
    session: AsyncSession,
) -> None:
    _, trial = await _trials(scope)
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident,), _ = await repository.list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=20, status=None)
    )
    owner = await _reviewer(scope, Role.OWNER)
    queued = await (await scope.get(ReviewAntifraudIncidentUseCase))(
        owner,
        ReviewAntifraudIncidentDto(
            incident_id=incident.id,
            decision=AntifraudDecision.BLOCK_ACCOUNT,
            note=None,
        ),
    )
    assert queued.status is AntifraudStatus.PENDING and not queued.automatic
    await (await scope.get(ApplyAntifraudActionUseCase)).system(incident.id)
    assert (await repository.get_by_id(incident.id)).status is AntifraudStatus.CONFIRMED
    user = await (await scope.get(UserRepository)).find_by_id(trial.user_id)
    assert user is not None and user.is_blocked
    assert "AntifraudPenaltyAppliedEvent" in await _event_types(session)


@pytest.mark.parametrize("reenable", [False, True])
async def test_turning_off_automation_reopens_a_queued_action(
    reenable: bool,
    scope: AsyncContainer,
    session: AsyncSession,
) -> None:
    _, trial = await _trials(scope, action=AntifraudAction.BLOCK_ACCOUNT)
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident_id,) = await repository.list_pending_actions(datetime_now(), 10)
    async with await scope.get(UnitOfWork):
        await repository.save_settings(AntifraudSettingsDto())
        if reenable:
            await repository.save_settings(
                AntifraudSettingsDto(enabled=True, action=AntifraudAction.BLOCK_ACCOUNT)
            )
    await (await scope.get(ApplyAntifraudActionUseCase)).system(incident_id)
    incident = await repository.get_by_id(incident_id)
    assert incident.status is AntifraudStatus.OPEN
    assert incident.failure is AntifraudFailure.POLICY_CHANGED
    user = await (await scope.get(UserRepository)).find_by_id(trial.user_id)
    assert user is not None and not user.is_blocked
    assert "AntifraudPenaltyAppliedEvent" not in await _event_types(session)


async def test_transient_panel_outage_defers_a_durable_retry(
    scope: AsyncContainer,
    session: AsyncSession,
    config: AppConfig,
    remnawave_store: FakeUserStore,
) -> None:
    _, trial = await _trials(scope, action=AntifraudAction.DISABLE_TRIAL)
    remnawave_store[trial.remnawave_user_id] = _user_payload(
        user_id=trial.remnawave_user_id,
        username="target",
        expire_at=trial.expire_at,
    )
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repository = await scope.get(AntifraudRepository)
    (incident_id,) = await repository.list_pending_actions(datetime_now(), 10)
    transport, _, _ = make_fake_remnawave_transport(remnawave_store)
    requests = 0

    async def intermittent_panel(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        if request.url.path.endswith("/actions/disable"):
            requests += 1
            if requests == 1:
                return httpx.Response(503, json={"message": "Test outage"})
        return await transport.handle_async_request(request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(intermittent_panel),
        base_url="http://fake-panel.test/api",
    ) as client:
        container = make_test_container(
            session, config, _PanelProvider(RemnawaveSDK(client=client))
        )
        try:
            async with container() as worker:
                apply = await worker.get(ApplyAntifraudActionUseCase)
                await apply.system(incident_id)
                await apply.system(incident_id)
                assert requests == 1
                pending = await repository.get_by_id(incident_id)
                assert pending.status is AntifraudStatus.PENDING
                assert pending.action_attempts == 1
                assert pending.action_due_at is not None
                assert pending.action_due_at > datetime_now()
                assert await repository.list_pending_actions(datetime_now(), 10) == []
                assert "AntifraudPenaltyAppliedEvent" not in await _event_types(session)
                async with await scope.get(UnitOfWork):
                    await repository.defer_action(incident_id, 1, datetime_now())
                await apply.system(incident_id)
        finally:
            await container.close()

    assert requests == 2
    assert (await repository.get_by_id(incident_id)).status is AntifraudStatus.CONFIRMED
    assert (await _event_types(session)).count("AntifraudPenaltyAppliedEvent") == 1


async def test_legacy_settings_do_not_override_journal(scope: AsyncContainer) -> None:
    await _trials(scope, action=AntifraudAction.BLOCK_ACCOUNT)
    async with await scope.get(UnitOfWork):
        await (await scope.get(BlacklistRepository)).update_settings(
            UpdateBlacklistSettingsDto(trial_device_block_enabled=True)
        )
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repo = await scope.get(AntifraudRepository)
    assert len(await repo.list_pending_actions(datetime_now(), 10)) == 1


async def test_journal_can_silence_customer_notice(
    scope: AsyncContainer, session: AsyncSession
) -> None:
    await _trials(scope, action=AntifraudAction.BLOCK_ACCOUNT)
    repo = await scope.get(AntifraudRepository)
    async with await scope.get(UnitOfWork):
        await repo.save_settings(
            AntifraudSettingsDto(
                enabled=True, action=AntifraudAction.BLOCK_ACCOUNT, notify_customer=False
            )
        )
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    (key,) = await repo.list_pending_actions(datetime_now(), 10)
    await (await scope.get(ApplyAntifraudActionUseCase)).system(key)
    assert (await repo.get_by_id(key)).status is AntifraudStatus.CONFIRMED
    assert "AntifraudPenaltyAppliedEvent" not in await _event_types(session)


@pytest.mark.parametrize("scenario", ["same_owner", "blocked", "interrupted"])
async def test_guarded_evidence_cannot_schedule_a_penalty(
    scope: AsyncContainer, session: AsyncSession, scenario: str
) -> None:
    first, repeat = await _trials(scope, action=AntifraudAction.BLOCK_ACCOUNT)
    repository = await scope.get(AntifraudRepository)
    async with await scope.get(UnitOfWork):
        if scenario == "same_owner":
            await session.execute(
                update(Subscription)
                .where(Subscription.id == first.id)
                .values(user_id=repeat.user_id)
            )
        elif scenario == "blocked":
            await session.execute(
                update(User).where(User.id == repeat.user_id).values(is_blocked=True)
            )
        else:
            evidence = (await repository.list_repeated_trials(datetime_now(), 10))[0]
            binding = TrialDeviceDto(
                subscription_id=repeat.id,
                fingerprint=evidence.fingerprint,
                first_seen_at=evidence.first_seen_at,
            )
            await repository.record_devices([binding], manual=True)
            await repository.record_devices([binding])
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    items, total = await repository.list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=20, status=None)
    )
    if scenario == "same_owner":
        assert total == 0
    else:
        assert total == 1 and items[0].status is AntifraudStatus.OPEN
        assert not items[0].automatic and items[0].action is None


@pytest.mark.parametrize("expired", [True, False])
async def test_historical_or_pre_policy_evidence_never_auto_enforces(
    scope: AsyncContainer, session: AsyncSession, expired: bool
) -> None:
    first, repeat = await _trials(scope, action=AntifraudAction.OBSERVE)
    repository = await scope.get(AntifraudRepository)
    async with await scope.get(UnitOfWork):
        if expired:
            await session.execute(
                update(Subscription)
                .where(Subscription.id == repeat.id)
                .values(expire_at=datetime_now() - timedelta(days=1))
            )
        await repository.save_settings(
            AntifraudSettingsDto(enabled=True, action=AntifraudAction.BLOCK_ACCOUNT)
        )
    detect = await scope.get(DetectRepeatedTrialsUseCase)
    assert (await detect.system()).incidents == 1
    assert (await detect.system()).incidents == 0
    assert not await repository.list_pending_actions(datetime_now(), 10)
    expected = AntifraudStatus.HISTORICAL if expired else AntifraudStatus.OPEN
    items, total = await repository.list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=10, status=expected)
    )
    assert total == 1
    item = items[0]
    assert item.action is None and not item.automatic
    accounts = await repository.account_history(item, include_payments=True)
    assert [a.user_id for a in accounts] == [repeat.user_id, first.user_id]
    assert all(a.trials == 1 and a.free_days == 30 and a.payments == [] for a in accounts)
    hidden = await repository.account_history(item, include_payments=False)
    assert all(a.payments is None for a in hidden)
    if not expired:
        return
    assert "AntifraudIncidentDetectedEvent" not in await _event_types(session)
    review = await scope.get(ReviewAntifraudIncidentUseCase)
    owner = await _reviewer(scope, Role.OWNER)
    with pytest.raises(ConflictError):
        await review(
            owner,
            ReviewAntifraudIncidentDto(
                incident_id=item.id, decision=AntifraudDecision.DISABLE_TRIAL, note=None
            ),
        )
    decision = ReviewAntifraudIncidentDto(
        incident_id=item.id, decision=AntifraudDecision.BLOCK_ONLY, note="manual"
    )
    result = await review(owner, decision)
    assert result.status is AntifraudStatus.CONFIRMED and not result.automatic
    users = await scope.get(UserRepository)
    current = await users.find_by_id(repeat.user_id)
    prior = await users.find_by_id(first.user_id)
    assert current and current.is_blocked
    assert prior and not prior.is_blocked
    assert not (await (await scope.get(BlacklistRepository)).get_blacklist()).telegram_ids
    with pytest.raises(ConflictError):
        await review(owner, decision)


async def test_three_owners_review(scope: AsyncContainer) -> None:
    first, second = await _trials(
        scope, action=AntifraudAction.BLOCK_ACCOUNT, observe_devices=False
    )
    repository = await scope.get(AntifraudRepository)
    async with await scope.get(UnitOfWork):
        third = await create_subscription(
            await scope.get(SubscriptionRepository),
            await scope.get(UserRepository),
            telegram_id=30003,
            remnawave_user_id=303,
            is_trial=True,
        )
    record = await scope.get(RecordTrialDeviceUseCase)
    now = datetime_now()
    for sub, days in [(first, 60), (second, 2), (third, 0)]:
        await record.system(
            RecordTrialDeviceDto(
                subscription_id=sub.id,
                hwid=_HWID,
                first_seen_at=now - timedelta(days=days),
            )
        )
    async with await scope.get(UnitOfWork):
        settings = await repository.get_settings()
        candidate = next(
            i
            for i in await repository.list_repeated_trials(datetime_now(), 100)
            if i.subscription_id == third.id
        )
        assert settings.eligible(now - timedelta(days=2), now, datetime_now())
        assert settings.eligible(candidate.previous_seen_at, now, datetime_now())
        assert candidate.previous_subscription_id == second.id


async def test_release_review(scope: AsyncContainer, remnawave_store: FakeUserStore) -> None:
    _, repeat = await _trials(scope)
    remnawave_store[repeat.remnawave_user_id] = _user_payload(
        user_id=repeat.remnawave_user_id,
        username=f"user-{repeat.id}",
        expire_at=repeat.expire_at,
    )
    await (await scope.get(DetectRepeatedTrialsUseCase)).system()
    repo = await scope.get(AntifraudRepository)
    (incident,), _ = await repo.list_incidents(
        ListAntifraudIncidentsDto(page=1, page_size=10, status=None)
    )
    owner = await _reviewer(scope, Role.OWNER)
    await (await scope.get(BlockTrialDeviceUseCase))(
        owner,
        BlockTrialDeviceDto(
            user_id=repeat.user_id,
            subscription_id=repeat.id,
            action=TrialDeviceAction.PAUSE,
            client_ip="",
        ),
    )
    review = await scope.get(ReviewAntifraudIncidentUseCase)
    decision = ReviewAntifraudIncidentDto(
        incident_id=incident.id, decision=AntifraudDecision.DISMISS, note=None
    )
    with patch.object(BlockTrialDeviceUseCase, "release_review", side_effect=OSError):
        pending = await review(owner, decision)
    assert pending.status is AntifraudStatus.PENDING
    assert pending.action_attempts == 1 and pending.release_hold_at is not None
    async with await scope.get(UnitOfWork):
        await repo.defer_action(incident.id, 1, datetime_now() - timedelta(seconds=1))
    worker = await scope.get(ApplyAntifraudActionUseCase)
    await worker.system(incident.id)
    await worker.system(incident.id)
    result = await repo.get_by_id(incident.id)
    assert result.status is AntifraudStatus.DISMISSED
    assert (await (await scope.get(SubscriptionRepository)).get_by_id(repeat.id)).admin_hold is None
    assert remnawave_store[repeat.remnawave_user_id]["status"] == "ACTIVE"
