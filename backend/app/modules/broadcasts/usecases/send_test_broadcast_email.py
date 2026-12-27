from dataclasses import replace

from loguru import logger

from app.core.config import AppConfig
from app.core.db.uow import UnitOfWork
from app.core.error_codes import ErrorCode
from app.core.exceptions import ValidationError
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.broadcasts.dto import SendTestBroadcastEmailDto
from app.modules.broadcasts.email_assets import (
    OutgoingEmailComposer,
    cabinet_unsubscribe_links,
    load_email_images,
    load_email_logo,
    load_email_parts,
)
from app.modules.broadcasts.recipient_repository import BroadcastRecipientRepository
from app.modules.broadcasts.referral import cabinet_links_allowed, referral_link_bases
from app.modules.broadcasts.repository import BroadcastRepository
from app.modules.email import (
    EmailOutcome,
    EmailSendError,
    SmtpBatchSender,
)
from app.modules.promocodes import PromocodeRepository
from app.modules.referrals import ReferralRepository
from app.modules.settings import GetPublicAppearanceImageUseCase, SettingsRepository
from app.modules.translations import TranslationRepository
from app.modules.users import UserDto


class SendTestBroadcastEmailUseCase(UseCase[SendTestBroadcastEmailDto, None, UserDto]):
    required_permission = Permission.BROADCASTS_EMAIL_TEST_SEND

    def __init__(
        self,
        broadcast_repository: BroadcastRepository,
        recipient_repository: BroadcastRecipientRepository,
        settings_repository: SettingsRepository,
        promocode_repository: PromocodeRepository,
        referral_repository: ReferralRepository,
        translation_repository: TranslationRepository,
        get_public_appearance_image_use_case: GetPublicAppearanceImageUseCase,
        batch_sender: SmtpBatchSender,
        config: AppConfig,
        uow: UnitOfWork,
    ) -> None:
        self._broadcast_repository = broadcast_repository
        self._recipient_repository = recipient_repository
        self._settings_repository = settings_repository
        self._promocode_repository = promocode_repository
        self._referral_repository = referral_repository
        self._translation_repository = translation_repository
        self._get_public_appearance_image_use_case = get_public_appearance_image_use_case
        self._batch_sender = batch_sender
        self._config = config
        self._uow = uow

    async def _execute(self, actor: UserDto, data: SendTestBroadcastEmailDto) -> None:
        async with self._uow:
            broadcast = await self._broadcast_repository.get_by_id(data.broadcast_id)
            if broadcast.default_locale not in broadcast.email_contents:
                raise ValidationError(
                    "The default locale has no email content",
                    code=ErrorCode.BROADCAST_DEFAULT_LOCALE_MISSING,
                )
            profile = (await self._settings_repository.get_email_settings()).profile(bulk=True)
            if not profile.is_configured:
                raise ValidationError("SMTP is not configured", code=ErrorCode.EMAIL_NOT_CONFIGURED)
            context = (await self._recipient_repository.recipient_contexts([actor.id]))[actor.id]
            parts = await load_email_parts(
                broadcast,
                [data.locale, broadcast.default_locale],
                broadcast_repository=self._broadcast_repository,
                settings_repository=self._settings_repository,
                promocode_repository=self._promocode_repository,
                translation_repository=self._translation_repository,
            )
            cabinet_allowed = await cabinet_links_allowed(
                broadcast, self._referral_repository, self._settings_repository
            )
            bot = await self._settings_repository.get_bot_settings()

        images = await load_email_images(self._config.media_dir, parts)
        brand, logo = await load_email_logo(self._get_public_appearance_image_use_case, parts.brand)
        composer = OutgoingEmailComposer(
            parts,
            images=images,
            brand=brand,
            logo=logo,
            unsubscribe=cabinet_unsubscribe_links(self._config),
            referral_bases=await referral_link_bases(
                cabinet_allowed, bot, self._config.cabinet.url
            ),
        )
        email = composer.compose(data.to, replace(context, language=data.locale), datetime_now())
        try:
            async with self._batch_sender.open(profile) as batch:
                result = await batch.send(email)
        except EmailSendError as error:
            raise ValidationError(
                f"Email failed: {error}", code=ErrorCode.BROADCAST_TEST_FAILED
            ) from error
        if result.outcome is not EmailOutcome.SENT:
            raise ValidationError(
                f"Email not sent: {result.error}", code=ErrorCode.BROADCAST_TEST_FAILED
            )
        logger.info(f"{actor.log} Sent test email for broadcast '{data.broadcast_id}'")
