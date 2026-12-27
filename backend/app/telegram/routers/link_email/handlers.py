import re
from typing import Final

from aiogram import Dispatcher
from aiogram.types import CallbackQuery, Message
from aiogram_dialog import DialogManager, ShowMode, StartMode
from aiogram_dialog.widgets.input import MessageInput
from aiogram_dialog.widgets.kbd import Keyboard
from dishka import FromDishka
from dishka.integrations.aiogram_dialog import inject
from fluentogram import TranslatorHub
from pydantic import EmailStr, TypeAdapter
from pydantic import ValidationError as PydanticValidationError
from redis.asyncio import Redis

from app.core.constants import REDIS_KEY_PREFIX, TTL_10M, USER_KEY
from app.core.error_codes import ErrorCode
from app.core.exceptions import AppError
from app.core.utils.email import normalize_email
from app.core.utils.rate_counter import hit_counter
from app.modules.cabinet_auth import is_allowed_domain
from app.modules.identity_links import (
    CanLinkEmailUseCase,
    RequestLinkEmailCodeDto,
    RequestLinkEmailCodeUseCase,
    VerifyLinkEmailCodeDto,
    VerifyLinkEmailCodeUseCase,
)
from app.modules.settings import GetCabinetAuthSettingsUseCase
from app.modules.users import UserDto
from app.telegram.i18n import get_translator
from app.telegram.legal_gate import gate_message_key
from app.telegram.middlewares.email_requirement import EMAIL_REQUIRED_KEY
from app.telegram.notice import answer_notice
from app.telegram.replay import replay_later
from app.telegram.states import LinkEmail, MainMenu

EMAIL_KEY: Final[str] = "email"
# letters one customer may have sent, whatever the addresses: a mailbox has its own limit
SEND_LIMIT: Final[int] = 5
_EMAIL_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(EmailStr)
_CODE_RE: Final[re.Pattern[str]] = re.compile(r"[0-9]{6}")
_NOTICE_BY_CODE: Final[dict[ErrorCode, str]] = {
    ErrorCode.CABINET_EMAIL_DISABLED: "ntf-link-email.unavailable",
    ErrorCode.EMAIL_CODE_EXPIRED: "ntf-link-email.code-expired",
    ErrorCode.EMAIL_CODE_INVALID: "ntf-link-email.code-invalid",
    ErrorCode.EMAIL_DOMAIN_NOT_ALLOWED: "ntf-link-email.domain-not-allowed",
    ErrorCode.MERGE_IDENTITY_CONFLICT: "ntf-link-email.already-linked",
}


def is_required(dialog_manager: DialogManager) -> bool:
    data = dialog_manager.start_data
    return isinstance(data, dict) and bool(data.get(EMAIL_REQUIRED_KEY))


def refusal_key(error: AppError) -> str:
    return _NOTICE_BY_CODE.get(error.code, "ntf-link-email.failed")


@inject
async def on_link_email(
    callback: CallbackQuery,
    widget: Keyboard,
    dialog_manager: DialogManager,
    can_link_email: FromDishka[CanLinkEmailUseCase],
    i18n: FromDishka[TranslatorHub],
) -> None:
    user: UserDto = dialog_manager.middleware_data[USER_KEY]
    if not await can_link_email(user):
        # an old menu message, or a button whose condition the admin removed
        key = "unavailable" if user.email is None else "already-linked"
        await answer_notice(callback, get_translator(i18n, user).get(f"ntf-link-email.{key}"))
        return
    await dialog_manager.start(LinkEmail.INPUT)


@inject
async def on_email_input(
    message: Message,
    widget: MessageInput,
    dialog_manager: DialogManager,
    request_code: FromDishka[RequestLinkEmailCodeUseCase],
    get_cabinet_auth_settings: FromDishka[GetCabinetAuthSettingsUseCase],
    redis: FromDishka[Redis],
    i18n: FromDishka[TranslatorHub],
) -> None:
    dialog_manager.show_mode = ShowMode.EDIT
    user: UserDto = dialog_manager.middleware_data[USER_KEY]
    runner = get_translator(i18n, user)
    try:
        email = _EMAIL_ADAPTER.validate_python(normalize_email(message.text or ""))
    except PydanticValidationError:
        await answer_notice(message, runner.get("ntf-link-email.invalid-email"))
        return
    # the usecase skips such an address silently, and the customer would wait for the code
    if not user.is_privileged and not is_allowed_domain(
        email, await get_cabinet_auth_settings.system()
    ):
        await answer_notice(message, runner.get("ntf-link-email.domain-not-allowed"))
        return
    key = f"{REDIS_KEY_PREFIX}ratelimit:bot_link_email:user:{user.id}"
    if await hit_counter(redis, key, TTL_10M) > SEND_LIMIT:
        await answer_notice(message, runner.get("ntf-link-email.too-many-attempts"))
        return
    try:
        await request_code(user, RequestLinkEmailCodeDto(email=email, locale=user.language))
    except AppError as error:
        await answer_notice(message, runner.get(refusal_key(error)))
        return
    dialog_manager.dialog_data[EMAIL_KEY] = email
    await dialog_manager.switch_to(LinkEmail.CODE)


@inject
async def on_code_input(
    message: Message,
    widget: MessageInput,
    dialog_manager: DialogManager,
    verify_code: FromDishka[VerifyLinkEmailCodeUseCase],
    redis: FromDishka[Redis],
    i18n: FromDishka[TranslatorHub],
) -> None:
    dialog_manager.show_mode = ShowMode.EDIT
    user: UserDto = dialog_manager.middleware_data[USER_KEY]
    runner = get_translator(i18n, user)
    code = "".join((message.text or "").split())
    if not _CODE_RE.fullmatch(code):
        await answer_notice(message, runner.get("ntf-link-email.code-invalid"))
        return
    email = dialog_manager.dialog_data[EMAIL_KEY]
    try:
        result = await verify_code(
            user, VerifyLinkEmailCodeDto(email=email, code=code, client_ip=None)
        )
    except AppError as error:
        await answer_notice(message, runner.get(refusal_key(error)))
        return
    if result.status == "merge_required":
        # merging shows what each account holds and asks to confirm: the cabinet's job
        await dialog_manager.switch_to(LinkEmail.TAKEN)
        return
    # the menu is drawn from this copy, read before the link
    dialog_manager.middleware_data[USER_KEY] = user.model_copy(update={"email": email})
    await answer_notice(message, runner.get("ntf-link-email.linked"))
    required = is_required(dialog_manager)
    await dialog_manager.start(MainMenu.MAIN, mode=StartMode.RESET_STACK)
    if not required or message.bot is None:
        return
    # the deep link the requirement stopped opens over the menu
    stopped = await redis.getdel(gate_message_key(user.id))
    if stopped is not None:
        dispatcher: Dispatcher = dialog_manager.middleware_data["dispatcher"]
        replay_later(dispatcher, message.bot, Message.model_validate_json(stopped))
