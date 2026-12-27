import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Optional

from app.core.config import AppConfig
from app.core.enums import Locale
from app.core.error_codes import ErrorCode
from app.core.exceptions import ValidationError
from app.modules.broadcasts.dto import (
    BroadcastDto,
    EmailImageDto,
    RecipientContextDto,
    ReferralLinkBasesDto,
)
from app.modules.broadcasts.email_html import email_image_ids
from app.modules.broadcasts.email_render import (
    BroadcastEmailRenderer,
    UnsubscribeLinks,
    unsubscribe_links,
)
from app.modules.broadcasts.render import load_unsubscribe_labels
from app.modules.broadcasts.repository import BroadcastRepository
from app.modules.broadcasts.storage import email_image_path
from app.modules.broadcasts.validation import promocode_is_usable
from app.modules.email import (
    EmailBrandDto,
    InlineImageDto,
    OutgoingEmailDto,
    load_email_brand,
    load_email_logo_image,
)
from app.modules.promocodes import PromocodeRepository
from app.modules.settings import GetPublicAppearanceImageUseCase, SettingsRepository
from app.modules.translations import TranslationRepository


@dataclass(frozen=True, kw_only=True)
class EmailParts:
    """What an email of the broadcast needs from the database, whoever it goes to."""

    broadcast: BroadcastDto
    promocode_code: Optional[str]
    unsubscribe_labels: dict[Locale, str]
    image_ids: set[int]
    image_rows: list[EmailImageDto]
    brand: EmailBrandDto
    zone: tzinfo


async def load_email_parts(
    broadcast: BroadcastDto,
    locales: list[Locale],
    *,
    broadcast_repository: BroadcastRepository,
    settings_repository: SettingsRepository,
    promocode_repository: PromocodeRepository,
    translation_repository: TranslationRepository,
) -> EmailParts:
    """Inside the transaction."""
    image_ids: set[int] = set().union(
        *(email_image_ids(c.html) for c in broadcast.email_contents.values())
    )
    return EmailParts(
        broadcast=broadcast,
        promocode_code=(
            await promocode_is_usable(promocode_repository, broadcast.promocode_id)
            if broadcast.promocode_id is not None
            else None
        ),
        unsubscribe_labels=await load_unsubscribe_labels(translation_repository, locales),
        image_ids=image_ids,
        image_rows=[
            i
            for i in await broadcast_repository.list_email_images(broadcast.id)
            if i.id in image_ids
        ],
        brand=await load_email_brand(settings_repository),
        zone=(await settings_repository.get_shop_settings()).zone,
    )


async def load_email_images(media_dir: Path, parts: EmailParts) -> dict[int, InlineImageDto]:
    if parts.image_ids - {i.id for i in parts.image_rows}:
        raise ValidationError(
            "Email references an unknown image", code=ErrorCode.BROADCAST_EMAIL_IMAGE_INVALID
        )
    images = await _read_email_images(media_dir, parts.broadcast.id, parts.image_rows)
    if images is None:
        raise ValidationError(
            "Email image is missing", code=ErrorCode.BROADCAST_EMAIL_IMAGE_INVALID
        )
    return images


def cabinet_unsubscribe_links(config: AppConfig) -> Optional[UnsubscribeLinks]:
    if not config.cabinet.url:
        return None
    return unsubscribe_links(config.cabinet.url, config.crypt_key.get_secret_value())


class OutgoingEmailComposer:
    """Emails as they are sent: images attached and referenced by cid."""

    def __init__(
        self,
        parts: EmailParts,
        *,
        images: dict[int, InlineImageDto],
        brand: EmailBrandDto,
        logo: Optional[InlineImageDto],
        unsubscribe: Optional[UnsubscribeLinks],
        referral_bases: ReferralLinkBasesDto,
    ) -> None:
        self._images = images
        self._logo = logo
        self._renderer = BroadcastEmailRenderer(
            parts.broadcast,
            promocode_code=parts.promocode_code,
            zone=parts.zone,
            brand=brand,
            unsubscribe=unsubscribe,
            unsubscribe_labels=parts.unsubscribe_labels,
            image_src=lambda i: f"cid:img-{i}",
            referral_bases=referral_bases,
        )

    def compose(self, to: str, context: RecipientContextDto, now: datetime) -> OutgoingEmailDto:
        rendered = self._renderer.render(context, now)
        attached = [self._images[i] for i in sorted(rendered.image_ids)]
        if self._logo is not None and "cid:logo" in rendered.html:
            attached.append(self._logo)
        return OutgoingEmailDto(
            to=to,
            subject=rendered.subject,
            text=rendered.text,
            html=rendered.html,
            images=attached,
            headers=rendered.headers,
        )


async def _read_email_images(
    media_dir: Path, broadcast_id: int, rows: list[EmailImageDto]
) -> Optional[dict[int, InlineImageDto]]:
    # None: a file is missing on disk
    images: dict[int, InlineImageDto] = {}
    for i in rows:
        path = email_image_path(media_dir, broadcast_id, i.id, i.extension)
        try:
            data = await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError:
            return None
        images[i.id] = InlineImageDto(cid=f"img-{i.id}", data=data, content_type=i.content_type)
    return images


async def load_email_logo(
    appearance: GetPublicAppearanceImageUseCase, brand: EmailBrandDto
) -> tuple[EmailBrandDto, Optional[InlineImageDto]]:
    if not brand.has_logo:
        return brand, None
    image = await load_email_logo_image(appearance)
    if image is None:
        return replace(brand, has_logo=False), None
    return brand, InlineImageDto(cid="logo", data=image.data, content_type=image.content_type)
