from datetime import datetime, timezone
from typing import Optional

from app.core.trial_inventory import device_key
from app.modules.antifraud.dto import TrialDeviceDto


def trial_device(subscription_id: int, hwid: str, seen_at: datetime) -> Optional[TrialDeviceDto]:
    key = device_key(hwid)
    if key is None:
        return None
    return TrialDeviceDto(
        subscription_id=subscription_id,
        fingerprint=key.hex(),
        first_seen_at=seen_at if seen_at.tzinfo else seen_at.replace(tzinfo=timezone.utc),
    )
