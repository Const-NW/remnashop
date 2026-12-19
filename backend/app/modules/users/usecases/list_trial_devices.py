from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.users.dto import TrialDeviceFilterDto, TrialDevicePageDto
from app.modules.users.repository import UserRepository


class ListTrialDevicesUseCase(UseCase[TrialDeviceFilterDto, TrialDevicePageDto]):
    required_permission = Permission.BLACKLIST_MATCHES_VIEW

    def __init__(self, user_repository: UserRepository, uow: UnitOfWork) -> None:
        self._users = user_repository
        self._uow = uow

    async def _execute(self, actor: Actor, data: TrialDeviceFilterDto) -> TrialDevicePageDto:
        async with self._uow:
            return await self._users.trial_device_page(data)
