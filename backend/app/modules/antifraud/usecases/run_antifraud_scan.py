import asyncio
from typing import Final, Optional

from loguru import logger

from app.core.actor import Actor
from app.core.constants import TIME_1M
from app.core.usecase import UseCase
from app.modules.antifraud.dto import (
    AntifraudScanResultDto,
    DetectRepeatedTrialsDto,
    ScanTrialDevicesDto,
)
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.antifraud.usecases.detect_repeated_trials import DetectRepeatedTrialsUseCase
from app.modules.antifraud.usecases.scan_trial_devices import ScanTrialDevicesUseCase

_SCAN_TIMEOUT: Final[int] = 30 * TIME_1M


class RunAntifraudScanUseCase(UseCase[str, None]):
    def __init__(
        self,
        antifraud_scan_store: AntifraudScanStore,
        scan_trial_devices_use_case: ScanTrialDevicesUseCase,
        detect_repeated_trials_use_case: DetectRepeatedTrialsUseCase,
    ) -> None:
        self._store = antifraud_scan_store
        self._scan = scan_trial_devices_use_case
        self._detect = detect_repeated_trials_use_case

    async def _execute(self, actor: Actor, scan_id: str) -> None:
        if not await self._store.renew(scan_id):
            return

        devices = incidents = 0
        failed = False
        try:
            async with asyncio.timeout(_SCAN_TIMEOUT):
                initial_total: Optional[int] = None
                while True:
                    page = await self._scan.system(ScanTrialDevicesDto(offset=devices))
                    if not page.scanned and devices < page.total:
                        raise ValueError(
                            f"The panel returned an empty HWID page at offset {devices}"
                        )
                    devices += page.scanned
                    if initial_total is None:
                        initial_total = page.total
                    # The initial total bounds a scan even while the panel adds devices.
                    if not page.scanned or devices >= min(initial_total, page.total):
                        break

                while True:
                    batch = await self._detect.system(DetectRepeatedTrialsDto(manual=True))
                    incidents += batch.incidents
                    if not batch.has_more:
                        break
        except Exception:
            logger.exception(f"Antifraud scan '{scan_id}' failed")
            failed = True

        await self._store.finish(
            AntifraudScanResultDto(id=scan_id, failed=failed, devices=devices, incidents=incidents)
        )
