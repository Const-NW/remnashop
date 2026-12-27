from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import auto
from typing import Optional

from pydantic import BaseModel, Field

from app.core.dto import BaseDto
from app.core.enums import UpperStrEnum


class AntifraudAction(UpperStrEnum):
    OBSERVE = auto()
    DISABLE_TRIAL = auto()
    BLOCK_ACCOUNT = auto()


class AntifraudDecision(UpperStrEnum):
    CONFIRM = auto()
    DISMISS = auto()
    BLOCK_ONLY = auto()
    DISABLE_TRIAL = auto()
    BLOCK_ACCOUNT = auto()


class AntifraudStatus(UpperStrEnum):
    HISTORICAL = auto()
    OPEN = auto()
    PENDING = auto()
    CONFIRMED = auto()
    DISMISSED = auto()


class AntifraudFailure(UpperStrEnum):
    TARGET_CHANGED = auto()
    ACTION_FAILED = auto()
    POLICY_CHANGED = auto()


@dataclass(frozen=True, kw_only=True)
class AntifraudSettingsDto:
    enabled: bool = False
    notify_customer: bool = True
    action: AntifraudAction = AntifraudAction.OBSERVE
    window_days: int = 30
    policy_since: Optional[datetime] = None

    def eligible(self, previous: datetime, current: datetime, now: datetime) -> bool:
        return (
            self.enabled
            and self.policy_since is not None
            and self.policy_since <= current <= now
            and previous < current
            and now - previous <= timedelta(days=self.window_days)
        )


@dataclass(frozen=True, kw_only=True)
class ScanTrialDevicesDto:
    offset: int


@dataclass(frozen=True, kw_only=True)
class TrialDeviceScanPageDto:
    bindings: tuple[tuple[bytes, int], ...] = ()
    scanned: int = 0
    total: int = 0


@dataclass(frozen=True, kw_only=True)
class DetectRepeatedTrialsDto:
    manual: bool


@dataclass(frozen=True, kw_only=True)
class RepeatedTrialsBatchDto:
    incidents: int = 0
    has_more: bool = False


class AntifraudScanResultDto(BaseModel):
    id: str
    failed: bool
    devices: int
    incidents: int
    groups: int = 0
    added: int = 0


@dataclass(frozen=True, kw_only=True)
class AntifraudScanStatusDto:
    running_id: Optional[str]
    last: Optional[AntifraudScanResultDto]


@dataclass(frozen=True, kw_only=True)
class TrialDeviceDto:
    subscription_id: int
    fingerprint: str
    first_seen_at: datetime


@dataclass(frozen=True, kw_only=True)
class RecordTrialDeviceDto:
    subscription_id: int
    hwid: str
    first_seen_at: datetime


@dataclass(frozen=True, kw_only=True)
class RepeatedTrialDto:
    subscription_id: int
    user_id: int
    previous_user_id: int
    historical: bool
    observe_only: bool
    previous_subscription_id: Optional[int]
    fingerprint: str
    first_seen_at: datetime
    previous_seen_at: datetime


class AntifraudPayment(BaseModel):
    paid_at: datetime
    amount: str
    currency: str
    refunded: bool


class AntifraudAccount(BaseModel):
    user_id: int
    trials: int
    free_days: Optional[int]
    payments: Optional[list[AntifraudPayment]]


class AntifraudIncidentDto(BaseDto):
    id: int
    user_id: Optional[int]
    subscription_id: Optional[int]
    previous_user_id: Optional[int] = None
    previous_subscription_id: Optional[int]
    fingerprint: str
    first_seen_at: datetime
    previous_seen_at: datetime
    status: AntifraudStatus
    action: Optional[AntifraudAction]
    automatic: bool
    review_note: Optional[str]
    reviewed_by_id: Optional[int]
    reviewed_at: Optional[datetime]
    failure: Optional[AntifraudFailure]
    accounts: list[AntifraudAccount] = Field(default_factory=list)
    action_attempts: int
    release_hold_at: Optional[datetime] = None
    action_due_at: Optional[datetime]
    created_at: datetime


@dataclass(frozen=True, kw_only=True)
class ListAntifraudIncidentsDto:
    page: int
    page_size: int
    status: Optional[AntifraudStatus]


@dataclass(frozen=True, kw_only=True)
class ReviewAntifraudIncidentDto:
    incident_id: int
    decision: AntifraudDecision
    note: Optional[str]
