from app.core.constants import ZERO_AMOUNT
from app.core.enums import Currency, PurchaseType
from app.modules.subscriptions import PurchaseSubscriptionDto, SubscriptionDto


def bonus_renewal(
    user_id: int,
    target: SubscriptionDto,
    days: int,
    key: str,
    *,
    refuse_disabled_target: bool = True,
) -> PurchaseSubscriptionDto:
    return PurchaseSubscriptionDto(
        user_id=user_id,
        plan_snapshot=target.plan_snapshot,
        duration_days=days,
        price_paid=ZERO_AMOUNT,
        currency=Currency.USD,
        purchase_type=PurchaseType.RENEW,
        target_subscription_id=target.id,
        idempotency_key=key,
        refuse_disabled_target=refuse_disabled_target,
        exact_days=True,
    )
