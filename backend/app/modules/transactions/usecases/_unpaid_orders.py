from typing import Optional

from loguru import logger

from app.core.enums import PurchaseChannel
from app.core.exceptions import ConflictError
from app.modules.transactions.dto import CheckTransactionPaymentDto, TransactionDto
from app.modules.transactions.ports import RecurringCheckout
from app.modules.transactions.repository import TransactionRepository
from app.modules.transactions.unpaid_orders import give_back_purchase_discount
from app.modules.transactions.usecases.check_transaction_payment import (
    CheckTransactionPaymentUseCase,
)
from app.modules.users import UserRepository


async def checked_with_gateway(
    order_ids: list[int], check_payment_use_case: CheckTransactionPaymentUseCase
) -> list[int]:
    """The orders that may be canceled, each first checked with its gateway: one paid
    meanwhile turns PAID here and is issued; one whose gateway didn't answer is left out.
    Outside any transaction."""
    checked = []
    for order_id in order_ids:
        try:
            await check_payment_use_case.system(
                CheckTransactionPaymentDto(transaction_id=order_id, client_ip=None)
            )
        except ConflictError:
            pass  # no status API for this gateway
        except Exception as error:  # an unanswered check keeps the order
            logger.warning(f"Kept unpaid order '{order_id}': {error}")
            continue
        checked.append(order_id)
    return checked


async def cancel_unpaid_order(
    order_id: int,
    user_id: int,
    channel: PurchaseChannel,
    *,
    transaction_repository: TransactionRepository,
    user_repository: UserRepository,
    recurring_checkout: RecurringCheckout,
) -> Optional[TransactionDto]:
    """Inside the caller's transaction; None when the order is no longer the
    customer's to cancel (paid, canceled already, a card charge on its way)."""
    order = await transaction_repository.cancel_own_pending(order_id, user_id)
    if order is None:
        return None
    await give_back_purchase_discount(user_repository, transaction_repository, order)
    await recurring_checkout.revoke_consent(order.recurring_consent_id, channel)
    return order
