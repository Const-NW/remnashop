from typing import Any

from aiogram_dialog import DialogManager
from dishka import FromDishka
from dishka.integrations.aiogram_dialog import inject
from fluentogram import TranslatorHub, TranslatorRunner

from app.core.config import AppConfig
from app.core.constants import USER_KEY
from app.modules.settings import GetCabinetAuthSettingsUseCase, GetShopSettingsUseCase
from app.modules.users import UserDto
from app.telegram.dialogs.rendering import label_with_icon, render_window_text
from app.telegram.i18n import get_translator
from app.telegram.routers.link_email.handlers import EMAIL_KEY, is_required


async def _support(
    dialog_manager: DialogManager,
    runner: TranslatorRunner,
    get_shop_settings: GetShopSettingsUseCase,
) -> dict[str, Any]:
    """The way out for a customer the letter never reaches while an email is required."""
    if not is_required(dialog_manager):
        return {"support_url": None}
    return {
        "support_url": (await get_shop_settings.system()).support_link,
        "support_text": label_with_icon(runner, "btn-menu.support"),
    }


@inject
async def input_getter(
    dialog_manager: DialogManager,
    get_shop_settings: FromDishka[GetShopSettingsUseCase],
    i18n: FromDishka[TranslatorHub],
    **kwargs: Any,
) -> dict[str, Any]:
    user: UserDto = dialog_manager.middleware_data[USER_KEY]
    runner = get_translator(i18n, user)
    required = is_required(dialog_manager)
    return {
        **await _support(dialog_manager, runner, get_shop_settings),
        "window_text": render_window_text(
            runner, "msg-link-email-required" if required else "msg-link-email-input"
        ),
        "can_go_back": not required,
        "back_text": label_with_icon(runner, "btn-back.general"),
    }


@inject
async def code_getter(
    dialog_manager: DialogManager,
    get_shop_settings: FromDishka[GetShopSettingsUseCase],
    i18n: FromDishka[TranslatorHub],
    **kwargs: Any,
) -> dict[str, Any]:
    user: UserDto = dialog_manager.middleware_data[USER_KEY]
    runner = get_translator(i18n, user)
    return {
        **await _support(dialog_manager, runner, get_shop_settings),
        "window_text": render_window_text(
            runner, "msg-link-email-code", email=dialog_manager.dialog_data.get(EMAIL_KEY, "")
        ),
        "change_text": label_with_icon(runner, "btn-link-email.change"),
    }


@inject
async def taken_getter(
    dialog_manager: DialogManager,
    config: FromDishka[AppConfig],
    get_cabinet_auth_settings: FromDishka[GetCabinetAuthSettingsUseCase],
    get_shop_settings: FromDishka[GetShopSettingsUseCase],
    i18n: FromDishka[TranslatorHub],
    **kwargs: Any,
) -> dict[str, Any]:
    user: UserDto = dialog_manager.middleware_data[USER_KEY]
    runner = get_translator(i18n, user)
    # a Mini App signs in by initData only, and opens over HTTPS only
    web_app = (
        await get_cabinet_auth_settings.system()
    ).telegram_enabled and config.cabinet.url.startswith("https://")
    return {
        **await _support(dialog_manager, runner, get_shop_settings),
        "window_text": render_window_text(
            runner, "msg-link-email-taken", email=dialog_manager.dialog_data.get(EMAIL_KEY, "")
        ),
        "cabinet_text": label_with_icon(runner, "btn-link-email.cabinet"),
        "cabinet_url": config.cabinet.url,
        "is_web_app": web_app,
        "is_link": not web_app,
        "change_text": label_with_icon(runner, "btn-link-email.change"),
    }
