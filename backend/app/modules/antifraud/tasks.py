from datetime import datetime
from typing import Final, cast

from dishka.integrations.taskiq import FromDishka, inject
from redis.asyncio import Redis

from app.core.broker import broker
from app.core.constants import TTL_5M
from app.core.utils.lock import cron_lock
from app.modules.antifraud.dispatch import ApplyAntifraudActionDispatch
from app.modules.antifraud.dto import RecordTrialDeviceDto
from app.modules.antifraud.usecases import (
    ApplyAntifraudActionUseCase,
    DetectRepeatedTrialsUseCase,
    ListPendingAntifraudActionsUseCase,
    RecordTrialDeviceUseCase,
    RunAntifraudScanUseCase,
    ScanTrialDevicesUseCase,
)

_CRON: Final[str] = "*/1 * * * *"


@broker.task(retry_on_error=True, max_retries=3)
@inject(patch_module=True)
async def run_antifraud_scan_task(
    scan_id: str, use_case: FromDishka[RunAntifraudScanUseCase]
) -> None:
    await use_case.system(scan_id)


@broker.task(retry_on_error=True)
@inject(patch_module=True)
async def record_antifraud_trial_device_task(
    use_case: FromDishka[RecordTrialDeviceUseCase],
    subscription_id: int,
    hwid: str,
    first_seen_at: str,
) -> None:
    await use_case.system(
        RecordTrialDeviceDto(
            subscription_id=subscription_id,
            hwid=hwid,
            first_seen_at=datetime.fromisoformat(first_seen_at),
        )
    )


@broker.task(schedule=[{"cron": _CRON}])
@inject(patch_module=True)
async def scan_antifraud_trial_devices_task(
    use_case: FromDishka[ScanTrialDevicesUseCase],
    redis: FromDishka[Redis],
) -> None:
    async with cron_lock(redis, "antifraud_scan", ttl_seconds=TTL_5M) as acquired:
        if acquired:
            await use_case.system()


@broker.task(schedule=[{"cron": _CRON}])
@inject(patch_module=True)
async def detect_antifraud_trials_task(
    use_case: FromDishka[DetectRepeatedTrialsUseCase],
    redis: FromDishka[Redis],
) -> None:
    async with cron_lock(redis, "antifraud_detect", ttl_seconds=TTL_5M) as acquired:
        if acquired:
            await use_case.system()


@broker.task(retry_on_error=True)
@inject(patch_module=True)
async def apply_antifraud_action_task(
    use_case: FromDishka[ApplyAntifraudActionUseCase],
    incident_id: int,
) -> None:
    await use_case.system(incident_id)


@broker.task(schedule=[{"cron": _CRON}])
@inject(patch_module=True)
async def dispatch_antifraud_actions_task(
    use_case: FromDishka[ListPendingAntifraudActionsUseCase],
    redis: FromDishka[Redis],
) -> None:
    async with cron_lock(redis, "antifraud_actions", ttl_seconds=TTL_5M) as acquired:
        if acquired:
            for incident_id in await use_case.system():
                await cast(ApplyAntifraudActionDispatch, apply_antifraud_action_task).kiq(
                    incident_id=incident_id
                )
