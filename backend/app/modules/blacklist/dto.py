from dataclasses import dataclass, field
from datetime import datetime
from enum import auto
from typing import Optional

from app.core.dto import BaseDto, TimestampMixin
from app.core.enums import BlacklistSubscriptionAction, UpperStrEnum


class BlacklistKind(UpperStrEnum):
    TELEGRAM_ID = auto()
    EMAIL = auto()


@dataclass(frozen=True, kw_only=True)
class BlacklistDto:
    telegram_ids: list[int] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)


@dataclass(frozen=True, kw_only=True)
class BlacklistSourceDto:
    id: int
    url: str
    name: Optional[str]
    enabled: bool
    entries_count: int
    last_synced_at: Optional[datetime]
    last_error: Optional[str]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, kw_only=True)
class BlacklistEntryInputDto:
    kind: BlacklistKind
    value: str


@dataclass(frozen=True, kw_only=True)
class AddBlacklistSourceDto:
    url: str
    name: Optional[str] = None


@dataclass(frozen=True, kw_only=True)
class UpdateBlacklistSourceDto:
    source_id: int
    enabled: bool


class BlacklistSettingsDto(BaseDto, TimestampMixin):
    subscription_action: BlacklistSubscriptionAction = BlacklistSubscriptionAction.NONE
    trial_device_block_enabled: bool = False
    trial_device_action: BlacklistSubscriptionAction = BlacklistSubscriptionAction.NONE


@dataclass(frozen=True, kw_only=True)
class UpdateBlacklistSettingsDto:
    subscription_action: Optional[BlacklistSubscriptionAction] = None
    trial_device_block_enabled: Optional[bool] = None
    trial_device_action: Optional[BlacklistSubscriptionAction] = None


@dataclass(frozen=True, kw_only=True)
class ParsedSourceList:
    telegram_ids: list[int] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)


@dataclass(frozen=True, kw_only=True)
class BlacklistOriginDto:
    # None = the manual list
    source_id: Optional[int] = None
    source_name: Optional[str] = None


@dataclass(frozen=True, kw_only=True)
class BlacklistOriginsDto:
    telegram_ids: dict[int, list[BlacklistOriginDto]] = field(default_factory=dict)
    emails: dict[str, list[BlacklistOriginDto]] = field(default_factory=dict)
