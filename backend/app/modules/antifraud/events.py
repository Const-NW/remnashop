from dataclasses import dataclass
from typing import ClassVar

from app.core.events import ActorEvent, ActorTargetEvent, EventCategory
from app.modules.antifraud.dto import AntifraudAction, AntifraudDecision


@dataclass(frozen=True, kw_only=True)
class AntifraudIncidentDetectedEvent(ActorTargetEvent):
    category: ClassVar[EventCategory] = EventCategory.SUBSCRIPTION
    incident_id: int
    subscription_id: int


@dataclass(frozen=True, kw_only=True)
class AntifraudIncidentReviewedEvent(ActorEvent):
    category: ClassVar[EventCategory] = EventCategory.SUBSCRIPTION
    incident_id: int
    decision: AntifraudDecision


@dataclass(frozen=True, kw_only=True)
class AntifraudPenaltyAppliedEvent(ActorTargetEvent):
    category: ClassVar[EventCategory] = EventCategory.SUBSCRIPTION
    incident_id: int
    subscription_id: int
    action: AntifraudAction


@dataclass(frozen=True, kw_only=True)
class AntifraudSettingsChangedEvent(ActorEvent):
    category: ClassVar[EventCategory] = EventCategory.SETTINGS
    changed_fields: list[str]


@dataclass(frozen=True, kw_only=True)
class AntifraudScanStartedEvent(ActorEvent):
    category: ClassVar[EventCategory] = EventCategory.SUBSCRIPTION
    scan_id: str
