from datetime import timedelta

from app.core.utils.time import datetime_now
from app.modules.antifraud.devices import trial_device
from app.modules.antifraud.dto import AntifraudSettingsDto


def test_ambiguous_device_or_time_never_enforces() -> None:
    now = datetime_now()
    for value in ("", " ", " padded", "x" * 65):
        assert trial_device(1, value, now) is None
    policy = AntifraudSettingsDto(enabled=True, policy_since=now, window_days=7)
    assert policy.eligible(now - timedelta(days=7), now, now)
    assert not policy.eligible(now - timedelta(days=365), now, now)
    assert not policy.eligible(now, now, now)
    assert not policy.eligible(now + timedelta(seconds=1), now, now)
