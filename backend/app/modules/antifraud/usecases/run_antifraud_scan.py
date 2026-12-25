import asyncio
from typing import Final

from loguru import logger

from app.core.actor import Actor
from app.core.constants import TIME_1M
from app.core.db.uow import UnitOfWork
from app.core.trial_inventory import inventory
from app.core.usecase import UseCase
from app.modules.antifraud.dto import (
    AntifraudScanResultDto,
    DetectRepeatedTrialsDto,
    ScanTrialDevicesDto,
)
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.antifraud.usecases.detect_repeated_trials import DetectRepeatedTrialsUseCase
from app.modules.antifraud.usecases.scan_trial_devices import ScanTrialDevicesUseCase
from app.modules.users import UserRepository

_SCAN_TIMEOUT: Final[int] = 30 * TIME_1M


class RunAntifraudScanUseCase(UseCase[str, None]):
    def __init__(
        self,
        antifraud_scan_store: AntifraudScanStore,
        user_repository: UserRepository,
        uow: UnitOfWork,
        scan_trial_devices_use_case: ScanTrialDevicesUseCase,
        detect_repeated_trials_use_case: DetectRepeatedTrialsUseCase,
    ) -> None:
        self._store = antifraud_scan_store
        self._users = user_repository
        self._uow = uow
        self._scan = scan_trial_devices_use_case
        self._detect = detect_repeated_trials_use_case

    async def _execute(self, actor: Actor, scan_id: str) -> None:
        if not await self._store.renew(scan_id):
            return

        devices = incidents = matched = added = 0
        failed = False
        try:
            async with asyncio.timeout(_SCAN_TIMEOUT):
                devices, groups = await inventory(
                    lambda offset: self._scan.system(ScanTrialDevicesDto(offset=offset))
                )
                async with self._uow:
                    matched, added, _ = await self._users.reconcile_trial_inventory(groups)

                while True:
                    batch = await self._detect.system(DetectRepeatedTrialsDto(manual=True))
                    incidents += batch.incidents
                    if not batch.has_more:
                        break
        except Exception:
            logger.exception(f"Antifraud scan '{scan_id}' failed")
            failed = True

        await self._store.finish(
            AntifraudScanResultDto(
                id=scan_id,
                failed=failed,
                devices=devices,
                incidents=incidents,
                groups=matched,
                added=added,
            )
        )
