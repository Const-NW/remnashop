from datetime import timedelta
from functools import partial
from typing import Final

from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.referrals.bonus_application_repository import BonusDayApplicationRepository
from app.modules.referrals.dispatch import ApplyBonusDaysDispatch

# past the task's own retries and the purchase claim of a killed attempt
_STALE_AFTER: Final[timedelta] = timedelta(minutes=30)


class SweepBonusDayApplicationsUseCase(UseCase[None, None]):
    """Queues again debited days whose task was lost or ran out of retries."""

    required_permission = None

    def __init__(
        self,
        application_repository: BonusDayApplicationRepository,
        uow: UnitOfWork,
        apply_bonus_days_dispatch: ApplyBonusDaysDispatch,
    ) -> None:
        self._application_repository = application_repository
        self._uow = uow
        self._apply_bonus_days_dispatch = apply_bonus_days_dispatch

    async def _execute(self, actor: Actor, data: None) -> None:
        now = datetime_now()
        async with self._uow:
            stale = await self._application_repository.take_stale(now - _STALE_AFTER, now=now)
            for application in stale:
                await self._uow.after_commit(
                    partial(
                        self._apply_bonus_days_dispatch.kiq,
                        user_id=application.user_id,
                        days=application.days,
                        idempotency_key=application.key,
                    )
                )
        if stale:
            logger.warning(f"Requeued {len(stale)} unfinished bonus days application(s)")
