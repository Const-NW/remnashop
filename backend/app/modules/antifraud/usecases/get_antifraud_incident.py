from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.modules.antifraud.dto import AntifraudIncidentDto
from app.modules.antifraud.repository import AntifraudRepository


class GetAntifraudIncidentUseCase(UseCase[int, AntifraudIncidentDto]):
    required_permission = Permission.ANTIFRAUD_DETAIL_VIEW

    def __init__(self, antifraud_repository: AntifraudRepository, uow: UnitOfWork) -> None:
        self._repository = antifraud_repository
        self._uow = uow

    async def _execute(self, actor: Actor, data: int) -> AntifraudIncidentDto:
        async with self._uow:
            incident = await self._repository.get_by_id(data)
            if PermissionPolicy.has_permission(actor, Permission.USERS_DETAIL_VIEW):
                incident.accounts = await self._repository.account_history(
                    incident,
                    include_payments=PermissionPolicy.has_permission(
                        actor, Permission.TRANSACTIONS_VIEW
                    ),
                )
            return incident
