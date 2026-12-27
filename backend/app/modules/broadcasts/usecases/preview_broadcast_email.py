import base64
from datetime import timedelta
from typing import Final

from app.core.actor import Actor
from app.core.config import AppConfig
from app.core.constants import REFERRAL_START_PREFIX, T_ME
from app.core.db.uow import UnitOfWork
from app.core.enums import Locale
from app.core.error_codes import ErrorCode
from app.core.exceptions import ValidationError
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.broadcasts.dto import (
    PreviewBroadcastEmailDto,
    RecipientContextDto,
    ReferralLinkBasesDto,
    RenderedEmailDto,
)
from app.modules.broadcasts.email_assets import (
    cabinet_unsubscribe_links,
    load_email_images,
    load_email_logo,
    load_email_parts,
)
from app.modules.broadcasts.email_render import (
    BroadcastEmailRenderer,
    UnsubscribeLinks,
)
from app.modules.broadcasts.repository import BroadcastRepository
from app.modules.email import InlineImageDto
from app.modules.promocodes import PromocodeRepository
from app.modules.settings import GetPublicAppearanceImageUseCase, SettingsRepository
from app.modules.translations import TranslationRepository

# the dashboard's Telegram preview shows the same sample customer (TelegramPreview.tsx)
_SAMPLE_PROMOCODE: Final[str] = "PROMO"
_SAMPLE_DAYS: Final[int] = 4
_SAMPLE_NAME_RU: Final[str] = "Анна"
_SAMPLE_NAME: Final[str] = "Anna"
_SAMPLE_REFERRAL_BASES: Final[ReferralLinkBasesDto] = ReferralLinkBasesDto(
    bot=f"{T_ME}your_bot?start={REFERRAL_START_PREFIX}", cabinet="https://cabinet.example/?ref="
)
_SAMPLE_REFERRAL_CODE: Final[str] = "a1b2c3"
# no cabinet URL yet: the footer still shows; sending is refused until one is set
_PLACEHOLDER_UNSUBSCRIBE: Final[UnsubscribeLinks] = UnsubscribeLinks(
    page=lambda _: "#", one_click=lambda _: "#"
)


def _data_uri(image: InlineImageDto) -> str:
    return f"data:{image.content_type};base64,{base64.b64encode(image.data).decode()}"


class PreviewBroadcastEmailUseCase(UseCase[PreviewBroadcastEmailDto, RenderedEmailDto]):
    required_permission = Permission.BROADCASTS_UPDATE

    def __init__(
        self,
        broadcast_repository: BroadcastRepository,
        settings_repository: SettingsRepository,
        promocode_repository: PromocodeRepository,
        translation_repository: TranslationRepository,
        get_public_appearance_image_use_case: GetPublicAppearanceImageUseCase,
        config: AppConfig,
        uow: UnitOfWork,
    ) -> None:
        self._broadcast_repository = broadcast_repository
        self._settings_repository = settings_repository
        self._promocode_repository = promocode_repository
        self._translation_repository = translation_repository
        self._get_public_appearance_image_use_case = get_public_appearance_image_use_case
        self._config = config
        self._uow = uow

    async def _execute(self, actor: Actor, data: PreviewBroadcastEmailDto) -> RenderedEmailDto:
        async with self._uow:
            broadcast = await self._broadcast_repository.get_by_id(data.broadcast_id)
            if broadcast.default_locale not in broadcast.email_contents:
                raise ValidationError(
                    "The default locale has no email content",
                    code=ErrorCode.BROADCAST_DEFAULT_LOCALE_MISSING,
                )
            parts = await load_email_parts(
                broadcast,
                [data.locale, broadcast.default_locale],
                broadcast_repository=self._broadcast_repository,
                settings_repository=self._settings_repository,
                promocode_repository=self._promocode_repository,
                translation_repository=self._translation_repository,
            )

        images = await load_email_images(self._config.media_dir, parts)
        brand, logo = await load_email_logo(self._get_public_appearance_image_use_case, parts.brand)
        renderer = BroadcastEmailRenderer(
            broadcast,
            promocode_code=parts.promocode_code or _SAMPLE_PROMOCODE,
            zone=parts.zone,
            brand=brand,
            unsubscribe=cabinet_unsubscribe_links(self._config) or _PLACEHOLDER_UNSUBSCRIBE,
            unsubscribe_labels=parts.unsubscribe_labels,
            image_src=lambda i: _data_uri(images[i]) if i in images else "",
            referral_bases=_SAMPLE_REFERRAL_BASES,
        )
        now = datetime_now()
        rendered = renderer.render(
            RecipientContextDto(
                user_id=0,
                name=_SAMPLE_NAME_RU if data.locale is Locale.RU else _SAMPLE_NAME,
                username="anna",
                language=data.locale,
                bonus_days=3,
                points=120,
                plan_name="Pro",
                expire_at=now + timedelta(days=_SAMPLE_DAYS),
                referral_code=_SAMPLE_REFERRAL_CODE,
            ),
            now,
        )
        if logo is not None:
            return RenderedEmailDto(
                subject=rendered.subject,
                html=rendered.html.replace("cid:logo", _data_uri(logo)),
                text=rendered.text,
                image_ids=rendered.image_ids,
                headers=rendered.headers,
            )
        return rendered
