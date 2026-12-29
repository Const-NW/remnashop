from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.advertising.events import AdLinkChangedEvent
from app.modules.advertising.repository import AdLinkRepository
from app.modules.promocodes import PromocodeRepository


class DeleteAdLinkUseCase(UseCase[int, None]):
    required_permission = Permission.AD_LINKS_DELETE

    def __init__(
        self,
        ad_link_repository: AdLinkRepository,
        promocode_repository: PromocodeRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
    ) -> None:
        self._ad_link_repository = ad_link_repository
        self._promocode_repository = promocode_repository
        self._uow = uow
        self._event_publisher = event_publisher

    async def _execute(self, actor: Actor, data: int) -> None:
        async with self._uow:
            ad_link = await self._ad_link_repository.get_by_id_for_update(data)
            # a live campaign's stats are lost only after it was paused on purpose
            if ad_link.is_active and await self._ad_link_repository.count_attributions(data) > 0:
                raise ConflictError(
                    f"AdLink '{data}' has attributions and is active -- deactivate it first",
                    code=ErrorCode.AD_LINK_HAS_ATTRIBUTIONS,
                )
            # its attributions go with it, and the promocode would match no one
            if await self._promocode_repository.has_live_for_ad_link(data, datetime_now()):
                raise ConflictError(
                    f"AdLink '{data}' is a condition of an active promocode",
                    code=ErrorCode.AD_LINK_USED_BY_PROMOCODE,
                )
            await self._ad_link_repository.delete(data)
            await self._event_publisher.publish(
                AdLinkChangedEvent(actor=actor, action="delete", ad_link_id=data)
            )
        logger.info(f"{actor.log} Deleted ad link '{data}'")
