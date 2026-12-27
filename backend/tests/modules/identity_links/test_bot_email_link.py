from typing import AsyncIterator, Optional

import pytest
from dishka import AsyncContainer

from app.core.db.uow import UnitOfWork
from app.modules.identity_links import (
    CanLinkEmailUseCase,
    RequestLinkEmailCodeDto,
    RequestLinkEmailCodeUseCase,
    VerifyLinkEmailCodeDto,
    VerifyLinkEmailCodeUseCase,
)
from app.modules.settings.dto import UpdateCabinetAuthSettingsDto, UpdateEmailSettingsDto
from app.modules.settings.repository import SettingsRepository
from app.modules.translations import TranslationRepository, ensure_translations_seeded
from app.modules.users.dto import CreateUserDto
from app.modules.users.repository import UserRepository
from tests.fakes.dispatch import RecordingDispatch


@pytest.fixture
async def request_container(container: AsyncContainer) -> AsyncIterator[AsyncContainer]:
    async with container() as scoped:
        yield scoped


@pytest.mark.parametrize(
    ("enabled", "smtp", "cabinet_url", "email", "offered"),
    [
        (True, True, "https://cab.example", None, True),
        (True, True, "https://cab.example", "me@gmail.com", False),
        (False, True, "https://cab.example", None, False),
        (True, False, "https://cab.example", None, False),
        (True, True, "", None, False),
    ],
)
async def test_email_is_offered_only_while_it_can_sign_in(
    settings_repository: SettingsRepository,
    user_repository: UserRepository,
    uow: UnitOfWork,
    config,
    monkeypatch,
    enabled: bool,
    smtp: bool,
    cabinet_url: str,
    email: Optional[str],
    offered: bool,
) -> None:
    monkeypatch.setattr(type(config.cabinet), "url", cabinet_url)
    async with uow:
        await settings_repository.update_cabinet_auth_settings(
            UpdateCabinetAuthSettingsDto(email_enabled=enabled)
        )
        if smtp:
            await settings_repository.update_email_settings(
                UpdateEmailSettingsDto(host="smtp.example.com", from_address="shop@example.com")
            )
    user = await user_repository.create(CreateUserDto(name="me", telegram_id=7101))
    user = user.model_copy(update={"email": email})

    assert await CanLinkEmailUseCase(settings_repository, config, uow)(user) is offered


async def test_a_code_from_the_bot_links_without_an_address(
    request_container: AsyncContainer,
    email_dispatch: RecordingDispatch,
    settings_repository: SettingsRepository,
    user_repository: UserRepository,
    translation_repository: TranslationRepository,
    uow: UnitOfWork,
    config,
) -> None:
    await ensure_translations_seeded(config, translation_repository)
    async with uow:
        await settings_repository.update_cabinet_auth_settings(
            UpdateCabinetAuthSettingsDto(email_enabled=True)
        )
        await settings_repository.update_email_settings(
            UpdateEmailSettingsDto(host="smtp.example.com", from_address="shop@example.com")
        )
    user = await user_repository.create(CreateUserDto(name="me", telegram_id=7102))
    request_code = await request_container.get(RequestLinkEmailCodeUseCase)
    verify_code = await request_container.get(VerifyLinkEmailCodeUseCase)

    await request_code(user, RequestLinkEmailCodeDto(email="new@gmail.com", locale=user.language))
    text = email_dispatch.messages[-1]["text"]
    code = next(word for word in text.split() if word.isdigit() and len(word) == 6)
    result = await verify_code(
        user, VerifyLinkEmailCodeDto(email="new@gmail.com", code=code, client_ip=None)
    )

    assert result.status == "linked"
    linked = await user_repository.find_by_id(user.id)
    assert linked is not None
    assert linked.email == "new@gmail.com"
