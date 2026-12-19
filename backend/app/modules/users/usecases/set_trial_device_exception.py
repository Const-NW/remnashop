from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import Role
from app.core.error_codes import ErrorCode
from app.core.exceptions import NotFoundError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.modules.blacklist import BlacklistRepository
from app.modules.users.dto import TrialDeviceExceptionDto
from app.modules.users.events import UserBlockChangedEvent
from app.modules.users.repository import UserRepository
from app.modules.users.visibility import assert_manageable, get_visible_target


class SetTrialDeviceExceptionUseCase(UseCase[TrialDeviceExceptionDto, bool]):
    required_permission = Permission.USERS_UNBLOCK

    def __init__(
        self,
        user_repository: UserRepository,
        blacklist_repository: BlacklistRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
    ) -> None:
        self._users = user_repository
        self._blacklist = blacklist_repository
        self._uow = uow
        self._events = event_publisher

    async def _execute(self, actor: Actor, data: TrialDeviceExceptionDto) -> bool:
        PermissionPolicy.require(actor, Permission.BLACKLIST_MATCHES_VIEW)
        PermissionPolicy.require(actor, Permission.BLACKLIST_SETTINGS_UPDATE)
        async with self._uow:
            user = await get_visible_target(self._users, actor, data.user_id, for_update=True)
            assert_manageable(actor, user)
            # A stale dialog must never release a later manual block.
            if (
                user.role is not Role.USER
                or (
                    data.exempt
                    and (
                        not user.is_blocked
                        or data.block_id is None
                        or user.trial_device_block_id != data.block_id
                    )
                )
                or (not data.exempt and not user.trial_device_exempt)
            ):
                raise NotFoundError("Trial device entry not found", code=ErrorCode.USER_NOT_FOUND)
            keep_block = user.is_blocked
            if data.exempt:
                keep_block = (
                    user.telegram_id is not None
                    and await self._blacklist.is_blacklisted_telegram_id(user.telegram_id)
                ) or (
                    user.email is not None
                    and await self._blacklist.is_blacklisted_email(user.email)
                )
            updated = await self._users.set_trial_device_exception(
                user.id, data.exempt, keep_block=keep_block
            )
            if data.exempt and not updated.is_blocked:
                await self._events.publish(
                    UserBlockChangedEvent(
                        actor=actor, action="unblock", target=updated, ip_address=data.client_ip
                    )
                )
        logger.info(f"{actor.log} Set trial device exception for user {user.id} to {data.exempt}")
        return updated.is_blocked
