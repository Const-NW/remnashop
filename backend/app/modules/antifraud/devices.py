import hashlib
from datetime import datetime, timezone
from typing import Optional

from app.modules.antifraud.dto import TrialDeviceDto


def trial_device(subscription_id: int, hwid: str, seen_at: datetime) -> Optional[TrialDeviceDto]:
    if not hwid or len(hwid) > 64 or hwid != hwid.strip():
        return None
    return TrialDeviceDto(
        subscription_id=subscription_id,
        fingerprint=hashlib.sha256(hwid.encode()).hexdigest(),
        first_seen_at=seen_at if seen_at.tzinfo else seen_at.replace(tzinfo=timezone.utc),
    )
