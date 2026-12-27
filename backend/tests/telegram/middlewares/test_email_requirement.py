from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram_dialog import Dialog, DialogManager, StartMode, Window, setup_dialogs
from aiogram_dialog.test_tools import BotClient, MockMessageManager
from aiogram_dialog.test_tools.keyboard import InlineButtonTextLocator
from aiogram_dialog.test_tools.memory_storage import JsonMemoryStorage
from aiogram_dialog.widgets.input import MessageInput
from aiogram_dialog.widgets.kbd import Button
from aiogram_dialog.widgets.text import Const
from redis.asyncio import Redis

from app.core.config import AppConfig
from app.core.constants import CONTAINER_KEY, TELEGRAM_LINK_CONFIRM_PREFIX, USER_KEY
from app.core.enums import Role
from app.modules.identity_links import CanLinkEmailUseCase
from app.modules.settings import BotRequirementsDto, GetBotRequirementsUseCase
from app.modules.subscriptions import ListOwnSubscriptionsUseCase
from app.modules.users import UserDto
from app.telegram.broadcast_callbacks import UNSUBSCRIBE_CALLBACK
from app.telegram.legal_gate import gate_message_key
from app.telegram.middlewares.email_requirement import (
    EMAIL_REQUIRED_KEY,
    EmailRequirementMiddleware,
    must_link_email,
)
from app.telegram.states import LinkEmail

_CUSTOMER = UserDto(id=77, name="c", telegram_id=1)


class _Menu(StatesGroup):
    MAIN = State()


def _container(
    *, required: bool = True, can_link: bool = True, subscribed: bool = True, redis: Any = None
) -> Any:
    requirements = BotRequirementsDto(email_required=required)
    provided = {
        GetBotRequirementsUseCase: MagicMock(system=AsyncMock(return_value=requirements)),
        CanLinkEmailUseCase: AsyncMock(return_value=can_link),
        ListOwnSubscriptionsUseCase: AsyncMock(return_value=[object()] if subscribed else []),
        Redis: redis,
    }
    return SimpleNamespace(get=AsyncMock(side_effect=provided.__getitem__))


@pytest.mark.parametrize(
    ("user", "container", "expected"),
    [
        (_CUSTOMER, _container(), True),
        (_CUSTOMER, _container(required=False), False),
        (_CUSTOMER, _container(can_link=False), False),
        (_CUSTOMER, _container(subscribed=False), False),
        (_CUSTOMER.model_copy(update={"email": "a@b.com"}), _container(), False),
        (_CUSTOMER.model_copy(update={"role": Role.ADMIN}), _container(), False),
    ],
    ids=["customer", "off", "no-email-sign-in", "newcomer", "linked", "staff"],
)
async def test_only_a_subscriber_without_an_email_must_link_one(
    user: UserDto, container: Any, expected: bool
) -> None:
    assert await must_link_email(container, user) is expected


@pytest.fixture
async def redis(config: AppConfig) -> Any:
    client = Redis.from_url(config.redis.dsn, decode_responses=True)
    yield client
    await client.aclose()


class _Chat:
    """The gate in a real dispatcher: a menu, the linking dialog and a plain callback."""

    def __init__(self, redis: Redis) -> None:
        self.user = _CUSTOMER
        self.seen: list[str] = []
        self.start_data: Any = None
        self.messages = MockMessageManager()

        async def on_start(message: Message, dialog_manager: DialogManager) -> None:
            self.seen.append(message.text or "")
            await dialog_manager.start(_Menu.MAIN, mode=StartMode.RESET_STACK)

        async def on_callback(callback: CallbackQuery) -> None:
            self.seen.append(callback.data or "")

        async def on_email(message: Message, widget: Any, manager: DialogManager) -> None:
            self.seen.append(f"email:{message.text}")
            self.start_data = manager.start_data

        async def on_press(callback: CallbackQuery, widget: Any, manager: DialogManager) -> None:
            self.seen.append(widget.widget_id)

        router = Router()
        router.message.register(on_start, CommandStart())
        router.callback_query.register(on_callback, F.data.contains(":"))
        self.dispatcher = Dispatcher(storage=JsonMemoryStorage())
        setup_dialogs(self.dispatcher, message_manager=self.messages)
        self.dispatcher.include_routers(
            router,
            Dialog(
                Window(
                    Const("menu"),
                    Button(Const("buy"), id="buy", on_click=on_press),
                    state=_Menu.MAIN,
                )
            ),
            Dialog(
                Window(
                    Const("ask"),
                    MessageInput(on_email),
                    Button(Const("own"), id="own", on_click=on_press),
                    state=LinkEmail.INPUT,
                )
            ),
        )
        container = _container(redis=redis)

        async def provide(handler: Any, event: Any, data: dict[str, Any]) -> Any:
            data[USER_KEY] = self.user
            data[CONTAINER_KEY] = container
            return await handler(event, data)

        self.dispatcher.message.outer_middleware(provide)
        self.dispatcher.callback_query.outer_middleware(provide)
        EmailRequirementMiddleware().setup_inner(self.dispatcher)
        self.client = BotClient(self.dispatcher)

    @property
    def shown(self) -> Optional[str]:
        return self.messages.last_message().text

    async def press(self, text: str) -> None:
        await self.client.click(self.messages.last_message(), InlineButtonTextLocator(text))

    async def callback(self, data: str) -> None:
        message = self.messages.last_message()
        assert message.reply_markup is not None
        button = message.reply_markup.inline_keyboard[0][0].model_copy(
            update={"callback_data": data}
        )
        locator = MagicMock(find_button=MagicMock(return_value=button))
        await self.client.click(message, locator)


async def test_a_start_opens_the_linking_dialog_that_then_works(redis: Redis) -> None:
    chat = _Chat(redis)

    await chat.client.send("/start")
    assert (chat.shown, chat.seen) == ("ask", [])

    await chat.press("own")
    await chat.client.send("me@gmail.com")

    assert chat.seen == ["own", "email:me@gmail.com"]
    assert chat.start_data == {EMAIL_REQUIRED_KEY: True}


async def test_no_command_or_foreign_button_slips_through_the_open_dialog(redis: Redis) -> None:
    chat = _Chat(redis)
    await chat.client.send("/start")

    await chat.client.send("/start")
    await chat.callback("ntf:renew")

    assert (chat.shown, chat.seen) == ("ask", [])


async def test_a_menu_drawn_before_the_requirement_leads_to_the_dialog(redis: Redis) -> None:
    chat = _Chat(redis)
    chat.user = _CUSTOMER.model_copy(update={"email": "a@b.com"})
    await chat.client.send("/start")
    assert chat.shown == "menu"

    chat.user = _CUSTOMER
    await chat.press("buy")

    assert (chat.shown, chat.seen) == ("ask", ["/start"])


@pytest.mark.parametrize("data", [f"{TELEGRAM_LINK_CONFIRM_PREFIX}x", UNSUBSCRIBE_CALLBACK])
async def test_answers_the_requirement_must_not_hold_back(redis: Redis, data: str) -> None:
    chat = _Chat(redis)
    await chat.client.send("/start")

    await chat.callback(data)

    assert chat.seen == [data]


async def test_a_cabinet_sign_in_link_passes(redis: Redis) -> None:
    chat = _Chat(redis)

    await chat.client.send("/start webauth_abcdefghijklmnopqrstuvwxyz")

    assert chat.shown == "menu"


async def test_only_a_deep_link_is_kept_for_later(redis: Redis) -> None:
    chat = _Chat(redis)
    await redis.delete(gate_message_key(_CUSTOMER.id))

    await chat.client.send("/start")
    assert await redis.get(gate_message_key(_CUSTOMER.id)) is None

    await chat.client.send("/start plan_pro")
    assert "plan_pro" in (await redis.get(gate_message_key(_CUSTOMER.id)) or "")
