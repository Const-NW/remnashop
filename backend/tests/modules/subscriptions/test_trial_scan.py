from datetime import timedelta

import pytest
from remnapy import RemnawaveSDK

from app.core.db.uow import UnitOfWork
from app.core.enums import BlacklistSubscriptionAction, Role, SubscriptionStatus
from app.core.exceptions import RemnawavePanelUnavailableError
from app.core.utils.time import datetime_now
from app.modules.blacklist import BlacklistRepository
from app.modules.blacklist.dto import UpdateBlacklistSettingsDto
from app.modules.subscriptions.repository import SubscriptionRepository
from app.modules.subscriptions.usecases.scan_trial_devices import ScanTrialDevicesUseCase
from app.modules.users.dto import TrialDeviceFilterDto, UserDto
from app.modules.users.repository import UserRepository
from tests.fakes.remnawave import FakeHwidStore
from tests.modules.subscriptions.factories import create_subscription

_OWNER = UserDto(id=100001, name="owner", role=Role.OWNER)


def _device(panel_id: int, key: str) -> dict[str, object]:
    now = datetime_now().isoformat()
    return {"userId": panel_id, "hwid": key, "createdAt": now, "updatedAt": now}


async def test_scan_is_review_only_across_pages(
    remnawave_sdk: RemnawaveSDK,
    remnawave_hwid_store: FakeHwidStore,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    blacklist_repository: BlacklistRepository,
    uow: UnitOfWork,
) -> None:
    async with uow:
        await blacklist_repository.update_settings(
            UpdateBlacklistSettingsDto(
                trial_device_block_enabled=True,
                trial_device_action=BlacklistSubscriptionAction.DELETE,
            )
        )
        old = await create_subscription(
            subscription_repository,
            user_repository,
            telegram_id=11111,
            remnawave_user_id=11,
            is_trial=True,
            status=SubscriptionStatus.EXPIRED,
            expire_at=datetime_now() - timedelta(days=2),
        )
        new = await create_subscription(
            subscription_repository,
            user_repository,
            telegram_id=22222,
            remnawave_user_id=22,
            is_trial=True,
        )
        other = await create_subscription(
            subscription_repository,
            user_repository,
            telegram_id=33333,
            remnawave_user_id=33,
            is_trial=True,
        )
    scan = ScanTrialDevicesUseCase(remnawave_sdk, user_repository, uow)
    remnawave_hwid_store[11] = [_device(11, "shared")]
    remnawave_hwid_store[44] = [_device(44, str(i)) for i in range(999)]
    remnawave_hwid_store[22] = [_device(22, "shared")]
    result = await scan(_OWNER, None)
    assert (result.devices, result.groups, result.added) == (1001, 1, 1)
    assert (await scan(_OWNER, None)).added == 0
    remnawave_hwid_store[33] = [_device(33, "shared")]
    again = await scan(_OWNER, None)
    assert (again.added, again.updated) == (1, 1)
    filters = TrialDeviceFilterDto(exempt=False, pending=True, search=None, page=1, page_size=10)
    async with uow:
        page = await user_repository.trial_device_page(filters)
        assert {row.id for row in page.items} == {new.user_id, other.user_id}
        assert all(len(row.matches) == 2 for row in page.items)
        for trial in (old, new, other):
            user = await user_repository.find_by_id(trial.user_id)
            assert user and not user.is_blocked
            assert (await subscription_repository.get_by_id(trial.id)).status == trial.status
        await user_repository.set_trial_device_exception(new.user_id, True, keep_block=False)
        await user_repository.set_blocked(other.user_id, True)
    assert (await scan(_OWNER, None)).added == 0
    async with uow:
        assert (await user_repository.trial_device_page(filters)).total == 0
        blocked = await user_repository.find_by_id(other.user_id)
        assert blocked and blocked.is_blocked
    remnawave_hwid_store[11].append(_device(11, "shared"))
    with pytest.raises(RemnawavePanelUnavailableError):
        await scan(_OWNER, None)


async def test_scan_remembers_a_single_trial_after_deletion(
    remnawave_sdk: RemnawaveSDK,
    remnawave_hwid_store: FakeHwidStore,
    subscription_repository: SubscriptionRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
) -> None:
    scan = ScanTrialDevicesUseCase(remnawave_sdk, user_repository, uow)
    async with uow:
        old = await create_subscription(
            subscription_repository,
            user_repository,
            telegram_id=11001,
            remnawave_user_id=101,
            is_trial=True,
        )
    remnawave_hwid_store[101] = [_device(101, "archive")]
    assert (await scan(_OWNER, None)).groups == 0
    async with uow:
        await subscription_repository.mark_deleted(old.id)
        later = await create_subscription(
            subscription_repository,
            user_repository,
            telegram_id=11002,
            remnawave_user_id=102,
            is_trial=True,
        )
    remnawave_hwid_store.clear()
    remnawave_hwid_store[102] = [_device(102, "archive")]
    assert (await scan(_OWNER, None)).added == 1
    assert (await scan(_OWNER, None)).added == 0
    async with uow:
        page = await user_repository.trial_device_page(
            TrialDeviceFilterDto(exempt=False, pending=True, search=None, page=1, page_size=10)
        )
        assert [entry.id for entry in page.items] == [later.user_id]
        (peer,) = page.items[0].matches
        assert peer.id == old.user_id and peer.trial_deleted
        assert (
            await subscription_repository.get_by_id(old.id)
        ).status is SubscriptionStatus.DELETED
        await user_repository.anonymize(old.user_id)
    assert (await scan(_OWNER, None)).groups == 0
