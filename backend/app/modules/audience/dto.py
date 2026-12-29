from datetime import datetime
from enum import auto
from typing import Optional

from pydantic import BaseModel, ConfigDict

from app.core.enums import Locale, UpperStrEnum


class AudienceSubscriptionFilter(UpperStrEnum):
    ACTIVE = auto()
    TRIAL = auto()
    EXPIRED = auto()
    LIMITED = auto()
    NONE = auto()


# also returned by the API: see core.dto.ResponseModel for the schema flag
class AudienceFiltersDto(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", json_schema_serialization_defaults_required=True
    )

    subscription: list[AudienceSubscriptionFilter] = []
    plan_ids: list[int] = []
    expires_within_days: Optional[int] = None
    expired_within_days: Optional[int] = None
    paid: Optional[bool] = None
    locales: list[Locale] = []
    registered_from: Optional[datetime] = None
    registered_to: Optional[datetime] = None
    ad_link_ids: list[int] = []
    referred: Optional[bool] = None
    not_connected_within_days: Optional[int] = None
    has_telegram: Optional[bool] = None
    has_email: Optional[bool] = None
