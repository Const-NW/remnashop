from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.antifraud.dto import AntifraudSettingsDto
from app.modules.antifraud.repository import AntifraudRepository


class GetAntifraudSettingsUseCase(UseCase[None, AntifraudSettingsDto]):
    required_permission = Permission.ANTIFRAUD_SETTINGS_VIEW

    def __init__(self, antifraud_repository: AntifraudRepository, uow: UnitOfWork) -> None:
        self._repository = antifraud_repository
        self._uow = uow

    async def _execute(self, actor: Actor, data: None) -> AntifraudSettingsDto:
        async with self._uow:
            return await self._repository.get_settings()
