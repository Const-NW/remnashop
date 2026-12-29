from typing import Final

from app.core.actor import Actor
from app.core.error_codes import ErrorCode
from app.core.exceptions import ValidationError
from app.core.utils.time import datetime_now
from app.modules.audience import AudienceFiltersDto, AudienceRepository, validate_audience_filters
from app.modules.promocodes.dto import PromocodeDto
from app.modules.settings import SettingsRepository

_NO_FILTERS: Final[AudienceFiltersDto] = AudienceFiltersDto()


class PromocodeAudience:
    """The customer filters of a promocode: checked when it is saved and, on
    the customer as they are now, each time they use it."""

    def __init__(
        self, audience_repository: AudienceRepository, settings_repository: SettingsRepository
    ) -> None:
        self._audience_repository = audience_repository
        self._settings_repository = settings_repository

    async def assert_valid(
        self, audience: AudienceFiltersDto, *, stored: AudienceFiltersDto = _NO_FILTERS
    ) -> None:
        validate_audience_filters(audience, code=ErrorCode.PROMOCODE_AUDIENCE_INVALID)
        # a plan or link deleted since it was picked doesn't block editing the rest
        if await self._audience_repository.has_missing_references(
            set(audience.plan_ids) - set(stored.plan_ids),
            set(audience.ad_link_ids) - set(stored.ad_link_ids),
        ):
            raise ValidationError(
                "Audience references a missing plan or ad link",
                code=ErrorCode.PROMOCODE_AUDIENCE_INVALID,
            )

    async def assert_matches(self, promo: PromocodeDto, actor: Actor) -> None:
        if promo.audience == _NO_FILTERS:
            return
        zone = (await self._settings_repository.get_shop_settings()).zone
        if not await self._audience_repository.matches(
            promo.audience, actor.id, datetime_now(), zone
        ):
            raise ValidationError(
                f"Promocode '{promo.code}' conditions don't match this user",
                code=ErrorCode.PROMOCODE_NOT_AVAILABLE,
            )
