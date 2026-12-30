from typing import Final

from app.core.error_codes import ErrorCode
from app.core.exceptions import ValidationError
from app.core.utils.time import range_start_utc
from app.modules.audience.dto import AudienceFiltersDto

MAX_FILTER_DAYS: Final[int] = 3650
MAX_NOT_CONNECTED_DAYS: Final[int] = 30


def validate_audience_filters(audience: AudienceFiltersDto, *, code: ErrorCode) -> None:
    for ids in (audience.plan_ids, audience.ad_link_ids):
        if any(value <= 0 for value in ids):
            raise ValidationError("Ids must be positive", code=code)
    for days in (audience.expires_within_days, audience.expired_within_days):
        if days is not None and not 0 < days <= MAX_FILTER_DAYS:
            raise ValidationError(f"Days must be between 1 and {MAX_FILTER_DAYS}", code=code)
    days = audience.not_connected_within_days
    if days is not None and not 0 < days <= MAX_NOT_CONNECTED_DAYS:
        raise ValidationError(f"Days must be between 1 and {MAX_NOT_CONNECTED_DAYS}", code=code)
    if (audience.registered_from is None) != (audience.registered_to is None):
        raise ValidationError("registered_from and registered_to go together", code=code)
    # one may carry a time zone and the other not
    registered_from = range_start_utc(audience.registered_from)
    registered_to = range_start_utc(audience.registered_to)
    if (
        registered_from is not None
        and registered_to is not None
        and registered_from > registered_to
    ):
        raise ValidationError("registered_from is after registered_to", code=code)
