from app.core.db.uow import UnitOfWork
from app.core.events import changed_fields
from app.core.exceptions import PermissionDeniedError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.modules.antifraud.dto import AntifraudSettingsDto
from app.modules.antifraud.events import AntifraudSettingsChangedEvent
from app.modules.antifraud.repository import AntifraudRepository
from app.modules.users import UserDto


class UpdateAntifraudSettingsUseCase(UseCase[AntifraudSettingsDto, AntifraudSettingsDto, UserDto]):
    required_permission = Permission.ANTIFRAUD_SETTINGS_MANAGE

    def __init__(
        self,
        antifraud_repository: AntifraudRepository,
        event_publisher: EventPublisher,
        uow: UnitOfWork,
    ) -> None:
        self._repository = antifraud_repository
        self._events = event_publisher
        self._uow = uow

    async def _execute(self, actor: UserDto, data: AntifraudSettingsDto) -> AntifraudSettingsDto:
        async with self._uow:
            previous = await self._repository.get_settings()
            if (
                previous.trial_device_action != data.trial_device_action
                and not PermissionPolicy.has_permission(actor, Permission.BLACKLIST_SETTINGS_UPDATE)
            ):
                raise PermissionDeniedError
            fields = changed_fields(
                previous, data, ("enabled", "action", "notify_customer", "trial_device_action")
            )
            if fields:
                await self._repository.save_settings(data)
                await self._events.publish(
                    AntifraudSettingsChangedEvent(actor=actor, changed_fields=fields)
                )
        return data
