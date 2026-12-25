from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.exceptions import NotFoundError
from app.core.usecase import UseCase
from app.modules.antifraud.devices import trial_device
from app.modules.antifraud.dto import RecordTrialDeviceDto
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.subscriptions import SubscriptionRepository


class RecordTrialDeviceUseCase(UseCase[RecordTrialDeviceDto, None]):
    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        subscription_repository: SubscriptionRepository,
        uow: UnitOfWork,
    ) -> None:
        self._antifraud = antifraud_repository
        self._subscriptions = subscription_repository
        self._uow = uow

    async def _execute(self, actor: Actor, data: RecordTrialDeviceDto) -> None:
        device = trial_device(data.subscription_id, data.hwid, data.first_seen_at)
        if device is None:
            return
        async with self._uow:
            if not (await self._antifraud.get_settings()).enabled:
                return
            try:
                trial = await self._subscriptions.get_by_id_for_update(data.subscription_id)
            except NotFoundError:
                return
            if trial.is_trial:
                await self._antifraud.record_devices([device])
