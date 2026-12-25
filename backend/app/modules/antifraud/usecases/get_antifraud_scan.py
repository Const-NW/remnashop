from app.core.actor import Actor
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.antifraud.dto import AntifraudScanStatusDto
from app.modules.antifraud.scan_store import AntifraudScanStore


class GetAntifraudScanUseCase(UseCase[None, AntifraudScanStatusDto]):
    required_permission = Permission.ANTIFRAUD_SCAN_STATUS_VIEW

    def __init__(self, antifraud_scan_store: AntifraudScanStore) -> None:
        self._store = antifraud_scan_store

    async def _execute(self, actor: Actor, data: None) -> AntifraudScanStatusDto:
        return await self._store.read()
