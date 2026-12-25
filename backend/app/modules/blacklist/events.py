from dataclasses import dataclass
from typing import ClassVar, Literal, Optional

from app.core.enums import BlacklistSubscriptionAction, TrialDeviceAction
from app.core.events import ActorEvent, EventCategory, SystemEvent
from app.modules.blacklist.dto import BlacklistKind


@dataclass(frozen=True, kw_only=True)
class BlacklistEntryChangedEvent(ActorEvent):
    category: ClassVar[EventCategory] = EventCategory.SETTINGS
    action: Literal["create", "delete"]
    kind: BlacklistKind
    value: str


@dataclass(frozen=True, kw_only=True)
class BlacklistReconciledEvent(SystemEvent):
    category: ClassVar[EventCategory] = EventCategory.USER
    blocked_user_ids: list[int]
    trial_subscription_id: Optional[int] = None
    manual_action: Optional[TrialDeviceAction] = None
    expected_action: Optional[TrialDeviceAction] = None


@dataclass(frozen=True, kw_only=True)
class BlacklistSourceChangedEvent(ActorEvent):
    category: ClassVar[EventCategory] = EventCategory.SETTINGS
    action: Literal["create", "delete", "disable", "enable", "sync"]
    source_id: Optional[int] = None


@dataclass(frozen=True, kw_only=True)
class BlacklistSettingsChangedEvent(ActorEvent):
    category: ClassVar[EventCategory] = EventCategory.SETTINGS
    subscription_action: BlacklistSubscriptionAction
    trial_device_block_enabled: bool = False
    trial_device_action: TrialDeviceAction = TrialDeviceAction.NONE
