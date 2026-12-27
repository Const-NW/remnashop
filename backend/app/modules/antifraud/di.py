from typing import cast

from dishka import Provider, Scope, provide, provide_all

from app.modules.antifraud.dispatch import RunAntifraudScanDispatch
from app.modules.antifraud.network import NetworkStore
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.antifraud.tasks import run_antifraud_scan_task
from app.modules.antifraud.usecases import (
    AcknowledgeNetworkIncidentUseCase,
    ApplyAntifraudActionUseCase,
    DetectRepeatedTrialsUseCase,
    GetAntifraudIncidentUseCase,
    GetAntifraudScanUseCase,
    GetAntifraudSettingsUseCase,
    GetGuardUseCase,
    GetNetworkReportUseCase,
    ListAntifraudIncidentsUseCase,
    ListPendingAntifraudActionsUseCase,
    RecordTrialDeviceUseCase,
    ReviewAntifraudIncidentUseCase,
    RunAntifraudScanUseCase,
    ScanTrialDevicesUseCase,
    StartAntifraudScanUseCase,
    UpdateAntifraudSettingsUseCase,
    UpdateGuardUseCase,
)


class AntifraudProvider(Provider):
    scope = Scope.REQUEST

    network_store = provide(NetworkStore)
    antifraud_repository = provide(AntifraudRepository)
    antifraud_scan_store = provide(AntifraudScanStore)
    use_cases = provide_all(
        ApplyAntifraudActionUseCase,
        DetectRepeatedTrialsUseCase,
        GetAntifraudIncidentUseCase,
        GetAntifraudScanUseCase,
        GetNetworkReportUseCase,
        GetGuardUseCase,
        UpdateGuardUseCase,
        AcknowledgeNetworkIncidentUseCase,
        GetAntifraudSettingsUseCase,
        ListAntifraudIncidentsUseCase,
        ListPendingAntifraudActionsUseCase,
        RecordTrialDeviceUseCase,
        ReviewAntifraudIncidentUseCase,
        RunAntifraudScanUseCase,
        ScanTrialDevicesUseCase,
        StartAntifraudScanUseCase,
        UpdateAntifraudSettingsUseCase,
    )

    @provide(scope=Scope.APP)
    def run_antifraud_scan_dispatch(self) -> RunAntifraudScanDispatch:
        return cast(RunAntifraudScanDispatch, run_antifraud_scan_task)


def get_antifraud_providers() -> list[Provider]:
    return [AntifraudProvider()]
