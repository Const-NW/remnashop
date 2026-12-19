from typing import Final, cast

from app.core.event_bus import EventBus
from app.core.events import StoredEvent
from app.modules.blacklist import BlacklistReconciledEvent
from app.modules.subscriptions.dispatch import ApplyBlacklistSubscriptionActionDispatch
from app.modules.subscriptions.tasks import apply_blacklist_subscription_action_task

_apply_blacklist_action: Final[ApplyBlacklistSubscriptionActionDispatch] = cast(
    ApplyBlacklistSubscriptionActionDispatch, apply_blacklist_subscription_action_task
)


async def _on_blacklist_reconciled(event: BlacklistReconciledEvent, entry: StoredEvent) -> None:
    await _apply_blacklist_action.kiq(
        user_ids=event.blocked_user_ids,
        trial_subscription_id=event.trial_subscription_id,
        manual_action=event.manual_action.value if event.manual_action is not None else None,
    )


def register_subscribers(bus: EventBus) -> None:
    bus.subscribe(BlacklistReconciledEvent, _on_blacklist_reconciled)
