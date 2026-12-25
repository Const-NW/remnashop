from remnapy import RemnawaveSDK

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import SubscriptionStatus
from app.core.exceptions import RetryableTaskError
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.subscriptions.dto import HoldReason
from app.modules.subscriptions.events import SwitchOffSource
from app.modules.subscriptions.lifecycle import SubscriptionLifecycleService
from app.modules.subscriptions.panel import drop_connections, panel_refused
from app.modules.subscriptions.repository import SubscriptionRepository


class DisableAntifraudTrialUseCase(UseCase[int, bool]):
    def __init__(
        self,
        subscription_repository: SubscriptionRepository,
        remnawave_sdk: RemnawaveSDK,
        lifecycle_service: SubscriptionLifecycleService,
        uow: UnitOfWork,
    ) -> None:
        self._subscriptions = subscription_repository
        self._sdk = remnawave_sdk
        self._lifecycle = lifecycle_service
        self._uow = uow

    async def _execute(self, actor: Actor, data: int) -> bool:
        async with self._uow:
            trial = await self._subscriptions.get_by_id_for_update(data)
            if (
                not trial.is_trial
                or await self._subscriptions.trial_protected(trial.user_id, trial.id)
                or trial.status not in (SubscriptionStatus.ACTIVE, SubscriptionStatus.DISABLED)
                or trial.expire_at <= datetime_now()
            ):
                return False
            # The panel user survives a trial conversion. Keep its trial row locked
            # through the call so conversion cannot write a paid plan over this claim.
            await self._disable_in_panel(trial.remnawave_user_id)
            if trial.admin_hold is None:
                await self._subscriptions.add_switch_off(
                    trial.id,
                    SwitchOffSource.ADMIN,
                    now=datetime_now(),
                    reason=HoldReason.OTHER,
                    comment="Antifraud review",
                    notify_customer=False,
                    trial_only=True,
                )
            await self._lifecycle.sync_status(trial.id, SubscriptionStatus.DISABLED)
            await drop_connections(self._sdk, trial.remnawave_user_id)
            return True

    async def _disable_in_panel(self, panel_user_id: int) -> None:
        try:
            status = (await self._sdk.users.disable_user(panel_user_id)).status
        except Exception as error:
            if not panel_refused(error):
                raise RetryableTaskError("Panel unavailable for antifraud trial disable") from error
            # The panel may have applied the previous attempt while its reply was lost.
            try:
                status = (await self._sdk.users.get_user_by_id(panel_user_id)).status
            except Exception:
                raise error from None
            if SubscriptionStatus(status) is not SubscriptionStatus.DISABLED:
                raise error
        if SubscriptionStatus(status) is not SubscriptionStatus.DISABLED:
            raise RuntimeError("Panel returned an unexpected status after disabling a trial")
