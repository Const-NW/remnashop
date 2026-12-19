from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.blacklist.dto import BlacklistSettingsDto, UpdateBlacklistSettingsDto
from app.modules.blacklist.events import BlacklistSettingsChangedEvent
from app.modules.blacklist.repository import BlacklistRepository


class UpdateBlacklistSettingsUseCase(UseCase[UpdateBlacklistSettingsDto, BlacklistSettingsDto]):
    required_permission = Permission.BLACKLIST_SETTINGS_UPDATE

    def __init__(
        self,
        blacklist_repository: BlacklistRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
    ) -> None:
        self._blacklist_repository = blacklist_repository
        self._uow = uow
        self._event_publisher = event_publisher

    async def _execute(
        self, actor: Actor, data: UpdateBlacklistSettingsDto
    ) -> BlacklistSettingsDto:
        async with self._uow:
            settings = await self._blacklist_repository.update_settings(data)
            await self._event_publisher.publish(
                BlacklistSettingsChangedEvent(
                    actor=actor,
                    subscription_action=settings.subscription_action,
                    trial_device_block_enabled=settings.trial_device_block_enabled,
                    trial_device_action=settings.trial_device_action,
                )
            )
        logger.info(f"{actor.log} Updated blacklist and trial device settings")
        return settings
