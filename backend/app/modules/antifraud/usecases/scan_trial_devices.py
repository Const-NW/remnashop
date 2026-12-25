from hashlib import sha256
from typing import Final, Optional

from remnapy import RemnawaveSDK
from remnapy.models import TableSort

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.usecase import UseCase
from app.modules.antifraud.devices import trial_device
from app.modules.antifraud.dto import ScanTrialDevicesDto, TrialDeviceScanPageDto
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.subscriptions import SubscriptionRepository

_SCAN_PAGE_SIZE: Final[int] = 500


class ScanTrialDevicesUseCase(UseCase[Optional[ScanTrialDevicesDto], TrialDeviceScanPageDto]):
    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        subscription_repository: SubscriptionRepository,
        remnawave_sdk: RemnawaveSDK,
        antifraud_scan_store: AntifraudScanStore,
        uow: UnitOfWork,
    ) -> None:
        self._antifraud = antifraud_repository
        self._subscriptions = subscription_repository
        self._sdk = remnawave_sdk
        self._scan_store = antifraud_scan_store
        self._uow = uow

    async def _execute(
        self, actor: Actor, data: Optional[ScanTrialDevicesDto]
    ) -> TrialDeviceScanPageDto:
        if data is None:
            if await self._scan_store.is_running():
                return TrialDeviceScanPageDto()
            async with self._uow:
                if not (await self._antifraud.get_settings()).enabled:
                    return TrialDeviceScanPageDto()
                offset = await self._antifraud.scan_offset()
        else:
            offset = data.offset

        page = await self._sdk.hwid.get_hwid_users(
            start=offset,
            size=_SCAN_PAGE_SIZE,
            # The panel keys a binding by user ID and HWID. Use both to break timestamp ties.
            sorting=[TableSort(id=key, desc=False) for key in ("createdAt", "userId", "hwid")],
        )
        total = int(page.total)
        if total < 0 or total != page.total:
            raise ValueError("The panel returned an invalid HWID binding count")
        devices = page.devices[:_SCAN_PAGE_SIZE]
        panel_ids = list({device.user_id for device in devices})
        async with self._uow:
            if data is None and not (await self._antifraud.get_settings()).enabled:
                return TrialDeviceScanPageDto()
            trials = await self._subscriptions.list_trial_ids_by_panel_user_ids(panel_ids)
            await self._antifraud.record_devices(
                [
                    observation
                    for device in devices
                    if (trial_id := trials.get(device.user_id)) is not None
                    if (observation := trial_device(trial_id, device.hwid, device.created_at))
                    is not None
                ],
                manual=data is not None,
            )
            if data is None:
                next_offset = offset + len(devices)
                await self._antifraud.set_scan_offset(
                    next_offset if devices and next_offset < total else 0
                )
        return TrialDeviceScanPageDto(
            scanned=len(devices),
            total=total,
            bindings=tuple(
                (sha256(device.hwid.encode()).digest(), device.user_id)
                for device in devices
                if data is not None and device.hwid.strip()
            ),
        )
