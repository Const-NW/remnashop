from functools import partial

from app.core.db.uow import UnitOfWork
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.antifraud.dispatch import RunAntifraudScanDispatch
from app.modules.antifraud.dto import AntifraudScanResultDto, AntifraudScanStatusDto
from app.modules.antifraud.events import AntifraudScanStartedEvent
from app.modules.antifraud.scan_store import AntifraudScanStore
from app.modules.users import UserDto


class StartAntifraudScanUseCase(UseCase[None, AntifraudScanStatusDto, UserDto]):
    required_permission = Permission.ANTIFRAUD_SCAN_START

    def __init__(
        self,
        antifraud_scan_store: AntifraudScanStore,
        run_antifraud_scan_dispatch: RunAntifraudScanDispatch,
        event_publisher: EventPublisher,
        uow: UnitOfWork,
    ) -> None:
        self._store = antifraud_scan_store
        self._dispatch = run_antifraud_scan_dispatch
        self._events = event_publisher
        self._uow = uow

    async def _execute(self, actor: UserDto, data: None) -> AntifraudScanStatusDto:
        scan_id = await self._store.claim()
        if scan_id is not None:
            try:
                async with self._uow:
                    await self._events.publish(
                        AntifraudScanStartedEvent(actor=actor, scan_id=scan_id)
                    )
                    await self._uow.after_commit(partial(self._dispatch.kiq, scan_id=scan_id))
            except BaseException:
                await self._store.finish(
                    AntifraudScanResultDto(id=scan_id, failed=True, devices=0, incidents=0)
                )
                raise
        return await self._store.read()
