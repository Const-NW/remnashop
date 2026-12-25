from typing import Final

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.antifraud.repository import AntifraudRepository

_ACTION_BATCH_SIZE: Final[int] = 50


class ListPendingAntifraudActionsUseCase(UseCase[None, list[int]]):
    def __init__(self, antifraud_repository: AntifraudRepository, uow: UnitOfWork) -> None:
        self._repository = antifraud_repository
        self._uow = uow

    async def _execute(self, actor: Actor, data: None) -> list[int]:
        async with self._uow:
            return await self._repository.list_pending_actions(datetime_now(), _ACTION_BATCH_SIZE)
