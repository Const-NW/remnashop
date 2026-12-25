from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from app.core.dto import ResponseModel
from app.core.enums import TrialDeviceAction
from app.modules.antifraud.dto import (
    AntifraudAccount,
    AntifraudAction,
    AntifraudDecision,
    AntifraudFailure,
    AntifraudStatus,
)


class AntifraudSettingsResponse(ResponseModel):
    enabled: bool
    notify_customer: bool = True
    action: AntifraudAction
    trial_device_action: Optional[TrialDeviceAction] = None


class AntifraudSettingsRequest(BaseModel):
    enabled: bool
    notify_customer: bool = True
    action: AntifraudAction
    trial_device_action: Optional[TrialDeviceAction] = None

    @model_validator(mode="after")
    def single_policy(self) -> "AntifraudSettingsRequest":
        if self.trial_device_action is not None and (
            not self.enabled or self.action is not AntifraudAction.OBSERVE
        ):
            raise ValueError("Choose one enabled HWID policy")
        return self


class AntifraudScanResultResponse(ResponseModel):
    id: str
    failed: bool
    devices: int
    incidents: int
    groups: int = 0
    added: int = 0


class AntifraudScanStatusResponse(ResponseModel):
    running_id: Optional[str]
    last: Optional[AntifraudScanResultResponse]


class AntifraudIncidentResponse(ResponseModel):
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
    created_at: datetime
    accounts: list[AntifraudAccount] = Field(default_factory=list)


class AntifraudIncidentPageResponse(ResponseModel):
    items: list[AntifraudIncidentResponse]
    total: int


class ReviewAntifraudIncidentRequest(BaseModel):
    decision: AntifraudDecision
    note: Optional[str] = Field(default=None, max_length=500)
