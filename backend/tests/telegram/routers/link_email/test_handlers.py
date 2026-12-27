import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest
from aiogram.types import Chat, Message
from aiogram_dialog import StartMode
from redis.asyncio import Redis

from app.core.constants import USER_KEY
from app.core.enums import Locale
from app.core.error_codes import ErrorCode
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.utils.time import datetime_now
from app.modules.identity_links import RequestLinkEmailCodeDto, VerifyLinkEmailCodeDto
from app.modules.settings import CabinetAuthSettingsDto, ShopSettingsDto
from app.modules.users import UserDto
from app.telegram.middlewares.email_requirement import EMAIL_REQUIRED_KEY
from app.telegram.routers.link_email import handlers
from app.telegram.routers.link_email.getters import input_getter, taken_getter
from app.telegram.routers.link_email.handlers import (
    _NOTICE_BY_CODE,
    EMAIL_KEY,
    SEND_LIMIT,
    on_code_input,
    on_email_input,
    on_link_email,
)
from app.telegram.states import LinkEmail, MainMenu

_LOCALES_DIR = Path(__file__).parents[4] / "assets" / "translations"


@pytest.fixture
def notices(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    notice = AsyncMock()
    monkeypatch.setattr(handlers, "answer_notice", notice)
    return notice


def _i18n() -> MagicMock:
    hub = MagicMock()
    hub.get_translator_by_locale.return_value.get.side_effect = lambda key, **kwargs: key
    return hub


def _manager(linked: Optional[str] = None, **dialog_data: Any) -> MagicMock:
    user = UserDto(id=uuid.uuid4().int % 10**9, name="me", language=Locale.EN, email=linked)
    return MagicMock(
        middleware_data={USER_KEY: user},
        dialog_data=dialog_data,
        start=AsyncMock(),
        switch_to=AsyncMock(),
    )


def _shop() -> MagicMock:
    shop = ShopSettingsDto(support_telegram="help")
    return MagicMock(system=AsyncMock(return_value=shop))


async def _send_email(
    manager: MagicMock, text: str, redis: Redis, request: AsyncMock, **settings: Any
) -> None:
    cabinet = CabinetAuthSettingsDto(id=1, email_enabled=True, **settings)
    await on_email_input.__dishka_orig_func__(
        SimpleNamespace(text=text),
        MagicMock(),
        manager,
        request_code=request,
        get_cabinet_auth_settings=MagicMock(system=AsyncMock(return_value=cabinet)),
        redis=redis,
        i18n=_i18n(),
    )


async def _send_code(
    manager: MagicMock, text: str, verify: AsyncMock, stopped: Optional[str] = None
) -> None:
    await on_code_input.__dishka_orig_func__(
        SimpleNamespace(text=text, bot=MagicMock()),
        MagicMock(),
        manager,
        verify_code=verify,
        redis=MagicMock(getdel=AsyncMock(return_value=stopped)),
        i18n=_i18n(),
    )


@pytest.mark.parametrize(
    ("offered", "email", "notice"),
    [
        (True, None, None),
        (False, None, "ntf-link-email.unavailable"),
        (False, "me@gmail.com", "ntf-link-email.already-linked"),
    ],
)
async def test_button_opens_the_dialog_only_while_an_email_can_be_linked(
    notices: AsyncMock, offered: bool, email: Optional[str], notice: Optional[str]
) -> None:
    manager = _manager(email)

    await on_link_email.__dishka_orig_func__(
        MagicMock(),
        MagicMock(),
        manager,
        can_link_email=AsyncMock(return_value=offered),
        i18n=_i18n(),
    )

    if notice is None:
        manager.start.assert_awaited_once_with(LinkEmail.INPUT)
        notices.assert_not_awaited()
    else:
        manager.start.assert_not_awaited()
        notices.assert_awaited_once_with(ANY, notice)


async def test_a_valid_address_gets_a_code(redis: Redis, notices: AsyncMock) -> None:
    manager, request = _manager(), AsyncMock()

    await _send_email(manager, " New@Gmail.com ", redis, request)

    request.assert_awaited_once_with(
        manager.middleware_data[USER_KEY],
        RequestLinkEmailCodeDto(email="new@gmail.com", locale=Locale.EN),
    )
    assert manager.dialog_data[EMAIL_KEY] == "new@gmail.com"
    manager.switch_to.assert_awaited_once_with(LinkEmail.CODE)


@pytest.mark.parametrize(
    ("text", "notice"),
    [("hello", "ntf-link-email.invalid-email"), ("a@b.com", "ntf-link-email.domain-not-allowed")],
)
async def test_an_unusable_address_is_refused_at_once(
    redis: Redis, notices: AsyncMock, text: str, notice: str
) -> None:
    manager, request = _manager(), AsyncMock()

    await _send_email(
        manager,
        text,
        redis,
        request,
        restrict_email_domains=True,
        allowed_email_domains=["gmail.com"],
    )

    request.assert_not_awaited()
    manager.switch_to.assert_not_awaited()
    notices.assert_awaited_once_with(ANY, notice)


async def test_one_customer_cannot_mail_many_addresses(redis: Redis, notices: AsyncMock) -> None:
    manager, request = _manager(), AsyncMock()

    for number in range(SEND_LIMIT + 1):
        await _send_email(manager, f"user{number}@gmail.com", redis, request)

    assert request.await_count == SEND_LIMIT
    notices.assert_awaited_once_with(ANY, "ntf-link-email.too-many-attempts")


async def test_the_right_code_links_and_opens_a_menu_that_knows_it(notices: AsyncMock) -> None:
    manager = _manager(**{EMAIL_KEY: "new@gmail.com"})
    verify = AsyncMock(return_value=SimpleNamespace(status="linked"))

    await _send_code(manager, "123 456", verify)

    assert verify.await_args is not None
    assert verify.await_args.args[1] == VerifyLinkEmailCodeDto(
        email="new@gmail.com", code="123456", client_ip=None
    )
    assert manager.middleware_data[USER_KEY].email == "new@gmail.com"
    notices.assert_awaited_once_with(ANY, "ntf-link-email.linked")
    manager.start.assert_awaited_once_with(MainMenu.MAIN, mode=StartMode.RESET_STACK)


@pytest.mark.parametrize("required", [True, False])
async def test_the_stopped_deep_link_opens_once_the_required_email_is_linked(
    notices: AsyncMock, monkeypatch: pytest.MonkeyPatch, required: bool
) -> None:
    replay = MagicMock()
    monkeypatch.setattr(handlers, "replay_later", replay)
    manager = _manager(**{EMAIL_KEY: "new@gmail.com"})
    manager.start_data = {EMAIL_REQUIRED_KEY: True} if required else None
    manager.middleware_data["dispatcher"] = MagicMock()
    stopped = Message(
        message_id=5,
        date=datetime_now(),
        chat=Chat(id=46, type="private"),
        text="/start plan_pro",
    )
    verify = AsyncMock(return_value=SimpleNamespace(status="linked"))

    await _send_code(manager, "123456", verify, stopped.model_dump_json())

    manager.start.assert_awaited_once_with(MainMenu.MAIN, mode=StartMode.RESET_STACK)
    assert [call.args[2].text for call in replay.call_args_list] == (
        ["/start plan_pro"] if required else []
    )


@pytest.mark.parametrize("required", [True, False])
async def test_a_required_email_offers_support_instead_of_a_way_back(
    monkeypatch: pytest.MonkeyPatch, required: bool
) -> None:
    getters = "app.telegram.routers.link_email.getters"
    monkeypatch.setattr(f"{getters}.render_window_text", lambda runner, key, **kwargs: key)
    monkeypatch.setattr(f"{getters}.label_with_icon", lambda runner, key: key)
    manager = _manager()
    manager.start_data = {EMAIL_REQUIRED_KEY: True} if required else None

    data = await input_getter.__dishka_orig_func__(manager, get_shop_settings=_shop(), i18n=_i18n())

    assert data["can_go_back"] is not required
    assert data["support_url"] == ("https://t.me/help" if required else None)
    assert data["window_text"] == f"msg-link-email-{'required' if required else 'input'}"


async def test_a_taken_address_leads_to_the_cabinet(notices: AsyncMock) -> None:
    manager = _manager(**{EMAIL_KEY: "new@gmail.com"})

    await _send_code(
        manager, "123456", AsyncMock(return_value=SimpleNamespace(status="merge_required"))
    )

    manager.switch_to.assert_awaited_once_with(LinkEmail.TAKEN)
    manager.start.assert_not_awaited()
    assert manager.middleware_data[USER_KEY].email is None


@pytest.mark.parametrize(
    ("error", "notice"),
    [
        (AuthenticationError("x", code=ErrorCode.EMAIL_CODE_INVALID), "code-invalid"),
        (AuthenticationError("x", code=ErrorCode.EMAIL_CODE_EXPIRED), "code-expired"),
        (ConflictError("x", code=ErrorCode.EMAIL_TAKEN), "failed"),
    ],
)
async def test_a_refused_code_stays_on_the_window(
    notices: AsyncMock, error: Exception, notice: str
) -> None:
    manager = _manager(**{EMAIL_KEY: "new@gmail.com"})

    await _send_code(manager, "123456", AsyncMock(side_effect=error))

    notices.assert_awaited_once_with(ANY, f"ntf-link-email.{notice}")
    manager.start.assert_not_awaited()
    manager.switch_to.assert_not_awaited()


async def test_text_that_is_no_code_costs_no_attempt(notices: AsyncMock) -> None:
    verify = AsyncMock()

    await _send_code(_manager(**{EMAIL_KEY: "new@gmail.com"}), "hello", verify)

    verify.assert_not_awaited()


@pytest.mark.parametrize(
    ("url", "telegram_enabled", "web_app"),
    [("https://cab", True, True), ("https://cab", False, False), ("http://cab", True, False)],
)
async def test_cabinet_opens_as_a_mini_app_only_where_it_signs_in(
    monkeypatch: pytest.MonkeyPatch, url: str, telegram_enabled: bool, web_app: bool
) -> None:
    getters = "app.telegram.routers.link_email.getters"
    monkeypatch.setattr(f"{getters}.render_window_text", lambda runner, key, **kwargs: key)
    monkeypatch.setattr(f"{getters}.label_with_icon", lambda runner, key: key)
    cabinet = CabinetAuthSettingsDto(id=1, telegram_enabled=telegram_enabled)

    data = await taken_getter.__dishka_orig_func__(
        _manager(**{EMAIL_KEY: "new@gmail.com"}),
        config=SimpleNamespace(cabinet=SimpleNamespace(url=url)),
        get_cabinet_auth_settings=MagicMock(system=AsyncMock(return_value=cabinet)),
        get_shop_settings=_shop(),
        i18n=_i18n(),
    )

    assert (data["is_web_app"], data["is_link"]) == (web_app, not web_app)


def test_every_refusal_has_a_text_in_each_locale() -> None:
    keys = {key.split(".", 1)[1] for key in _NOTICE_BY_CODE.values()} | {"failed"}
    for menu in _LOCALES_DIR.glob("*/menu.ftl"):
        block = menu.read_text().split("\nntf-link-email =")[1].split("\n\n")[0]
        assert all(f"    .{key} =" in block for key in keys), menu
