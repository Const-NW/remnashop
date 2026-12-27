from app.core.config import AppConfig
from app.core.db.uow import UnitOfWork
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.settings import SettingsRepository
from app.modules.users import UserDto


class CanLinkEmailUseCase(UseCase[None, bool, UserDto]):
    """Whether the bot offers to link an email: the account has none, and it would sign in."""

    required_permission = Permission.PUBLIC

    def __init__(
        self, settings_repository: SettingsRepository, config: AppConfig, uow: UnitOfWork
    ) -> None:
        self._settings_repository = settings_repository
        self._config = config
        self._uow = uow

    async def _execute(self, user: UserDto, data: None) -> bool:
        if user.email is not None or user.is_review_account or not self._config.cabinet.url:
            return False
        async with self._uow:
            cabinet = await self._settings_repository.get_cabinet_auth_settings()
            if not cabinet.email_enabled:
                return False
            return (await self._settings_repository.get_email_settings()).is_configured
