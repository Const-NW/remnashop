from typing import Any, Awaitable, Callable, ClassVar, Final, Optional

from aiogram.types import CallbackQuery, Message, TelegramObject
from aiogram_dialog import DialogManager, ShowMode, StartMode
from aiogram_dialog.utils import remove_intent_id
from dishka import AsyncContainer
from redis.asyncio import Redis

from app.core.constants import (
    CONTAINER_KEY,
    TELEGRAM_LINK_CALLBACK_PREFIX,
    USER_KEY,
)
from app.modules.identity_links import CanLinkEmailUseCase
from app.modules.settings import GetBotRequirementsUseCase
from app.modules.subscriptions import ListOwnSubscriptionsUseCase
from app.modules.users import UserDto
from app.telegram.legal_gate import LEGAL_GATE_CALLBACK_PREFIXES
from app.telegram.middlewares._codes import parse_webauth_token
from app.telegram.middlewares.base import (
    EventTypedMiddleware,
    MiddlewareEventType,
    is_successful_payment,
)
from app.telegram.middlewares.requirements import REQUIREMENT_CALLBACKS, remember_stopped
from app.telegram.states import LinkEmail

# start data of a linking dialog the customer can't leave without an email
EMAIL_REQUIRED_KEY: Final[str] = "email_required"
# a taken address is merged in the cabinet, and signing in there may need the bot's answer
_OPEN_CALLBACK_PREFIXES: Final[tuple[str, ...]] = (
    *LEGAL_GATE_CALLBACK_PREFIXES,
    TELEGRAM_LINK_CALLBACK_PREFIX,
)


async def must_link_email(container: AsyncContainer, user: UserDto) -> bool:
    """Whether the shop keeps this customer out of the bot until they link an email."""
    if user.is_privileged or user.email is not None:
        return False
    if not (await (await container.get(GetBotRequirementsUseCase)).system()).email_required:
        return False
    # without working email sign-in nobody could meet the requirement
    if not await (await container.get(CanLinkEmailUseCase))(user):
        return False
    # a newcomer picks a trial or pays first
    return bool(await (await container.get(ListOwnSubscriptionsUseCase))(user))


async def ask_email(dialog_manager: DialogManager) -> None:
    await dialog_manager.start(
        LinkEmail.INPUT,
        data={EMAIL_REQUIRED_KEY: True},
        mode=StartMode.RESET_STACK,
        show_mode=ShowMode.DELETE_AND_SEND,
    )


def _is_linking(event: TelegramObject, dialog_manager: DialogManager) -> bool:
    """The event belongs to the linking dialog, not only arrives while it is open."""
    if isinstance(event, CallbackQuery):
        own = remove_intent_id(event.data or "")[0] is not None
    else:
        own = isinstance(event, Message) and not (event.text or "").startswith("/")
    return (
        own
        and dialog_manager.has_context()
        and dialog_manager.current_context().state.group is LinkEmail
    )


class EmailRequirementMiddleware(EventTypedMiddleware):
    """Inner, unlike the other requirements: only there is a dialog manager to open the dialog."""

    __event_types__: ClassVar[list[MiddlewareEventType]] = [
        MiddlewareEventType.MESSAGE,
        MiddlewareEventType.CALLBACK_QUERY,
    ]

    async def middleware_logic(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: Optional[UserDto] = data.get(USER_KEY)
        dialog_manager: Optional[DialogManager] = data.get("dialog_manager")
        if user is None or dialog_manager is None or is_successful_payment(event):
            return await handler(event, data)
        if isinstance(event, CallbackQuery) and (
            event.data in REQUIREMENT_CALLBACKS
            or (event.data or "").startswith(_OPEN_CALLBACK_PREFIXES)
        ):
            return await handler(event, data)
        if parse_webauth_token(event) or _is_linking(event, dialog_manager):
            return await handler(event, data)

        container: AsyncContainer = data[CONTAINER_KEY]
        if not await must_link_email(container, user):
            return await handler(event, data)
        # a deep link goes on once the email is linked; a bare /start only opens the menu
        if isinstance(event, Message) and (event.text or "").startswith("/start "):
            await remember_stopped(event, user, await container.get(Redis))
        await ask_email(dialog_manager)
        if isinstance(event, CallbackQuery):
            await event.answer()
        return None
