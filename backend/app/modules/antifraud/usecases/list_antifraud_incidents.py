from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.antifraud.dto import AntifraudIncidentDto, ListAntifraudIncidentsDto
from app.modules.antifraud.repository import AntifraudRepository


class ListAntifraudIncidentsUseCase(
    UseCase[ListAntifraudIncidentsDto, tuple[list[AntifraudIncidentDto], int]]
):
    required_permission = Permission.ANTIFRAUD_VIEW

    def __init__(self, antifraud_repository: AntifraudRepository, uow: UnitOfWork) -> None:
        self._repository = antifraud_repository
        self._uow = uow

    async def _execute(
        self, actor: Actor, data: ListAntifraudIncidentsDto
    ) -> tuple[list[AntifraudIncidentDto], int]:
        async with self._uow:
            return await self._repository.list_incidents(data)
