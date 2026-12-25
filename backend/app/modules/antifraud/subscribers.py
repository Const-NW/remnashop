from typing import Union, cast

from app.core.event_bus import EventBus
from app.core.events import StoredEvent
from app.modules.antifraud.dispatch import RecordTrialDeviceDispatch
from app.modules.antifraud.tasks import record_antifraud_trial_device_task
from app.modules.subscriptions import SubscriptionDeviceAddedEvent, SubscriptionDeviceRemovedEvent


async def _on_trial_device(
    event: Union[SubscriptionDeviceAddedEvent, SubscriptionDeviceRemovedEvent],
    entry: StoredEvent,
) -> None:
    if event.is_trial is False:
        return
    await cast(RecordTrialDeviceDispatch, record_antifraud_trial_device_task).kiq(
        subscription_id=event.subscription_id,
        hwid=event.hwid,
        first_seen_at=event.device_created_at or entry.occurred_at.isoformat(),
    )


def register_subscribers(bus: EventBus) -> None:
    bus.subscribe(SubscriptionDeviceAddedEvent, _on_trial_device)
    bus.subscribe(SubscriptionDeviceRemovedEvent, _on_trial_device)
