from functools import partial

from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.enums import FulfillmentHold, TransactionStatus
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.subscriptions import PurchaseIdempotencyRepository, PurchaseSubscriptionDispatch
from app.modules.transactions.dto import FulfillTransactionDto, TransactionWithUserDto
from app.modules.transactions.events import TransactionFulfilledManuallyEvent
from app.modules.transactions.fulfillment import dispatch_fulfillment, link_fulfilled_order
from app.modules.transactions.ports import RecurringOrderHooks
from app.modules.transactions.repository import TransactionRepository
from app.modules.transactions.unpaid_orders import UNPAID_FINAL
from app.modules.transactions.visibility import visible_transaction
from app.modules.users import UserRepository


class FulfillTransactionUseCase(UseCase[FulfillTransactionDto, TransactionWithUserDto]):
    required_permission = Permission.TRANSACTIONS_FULFILL

    def __init__(
        self,
        transaction_repository: TransactionRepository,
        idempotency_repository: PurchaseIdempotencyRepository,
        user_repository: UserRepository,
        event_publisher: EventPublisher,
        uow: UnitOfWork,
        purchase_dispatch: PurchaseSubscriptionDispatch,
        recurring_hooks: RecurringOrderHooks,
    ) -> None:
        self._transaction_repository = transaction_repository
        self._idempotency_repository = idempotency_repository
        self._user_repository = user_repository
        self._event_publisher = event_publisher
        self._uow = uow
        self._recurring_hooks = recurring_hooks
        self._purchase_dispatch = purchase_dispatch

    async def _execute(self, actor: Actor, data: FulfillTransactionDto) -> TransactionWithUserDto:
        async with self._uow:
            # two admins clicking at once: the second waits here and sees the first's result
            order = await self._transaction_repository.get_by_id_for_update(data.transaction_id)
            user = await self._user_repository.find_by_id(order.user_id)
            unpaid = order.status in UNPAID_FINAL
            if (
                order.is_test
                or user is None
                or user.deleted_at is not None
                or not (unpaid or order.awaiting_fulfillment)
            ):
                raise ConflictError(
                    f"Transaction '{order.id}' can't be fulfilled",
                    code=ErrorCode.PAYMENT_ORDER_NOT_FULFILLABLE,
                )

            linked = await self._idempotency_repository.find_subscription_id(order.idempotency_key)
            if linked is not None:
                # already provisioned, the reconciliation sweep just hasn't recorded it
                marked = await link_fulfilled_order(
                    self._transaction_repository, self._idempotency_repository, order, linked
                )
                if marked is not None:
                    await self._recurring_hooks.on_fulfilled(marked, linked)
            else:
                if order.fulfillment_hold is FulfillmentHold.PLAN_CHANGED:
                    # renewing the plan it changed to is the admin's call; kept on the
                    # order, so the sweep's redispatch carries it too
                    await self._transaction_repository.approve_fulfillment(order.id)
                    order = order.model_copy(
                        update={"fulfillment_hold": None, "fulfillment_approved": True}
                    )
                elif order.fulfillment_hold is not None:
                    await self._transaction_repository.clear_fulfillment_hold(order.id)
                    if order.fulfillment_hold is FulfillmentHold.PURCHASE_DISCOUNT_SPENT:
                        # back with the customer since (another order of theirs
                        # expired): this one spends it; a no-op while it's gone
                        await self._user_repository.spend_purchase_discount(
                            order.user_id, order.discount_percent
                        )
                    order = order.model_copy(update={"fulfillment_hold": None})
                if unpaid:
                    changed = await self._transaction_repository.mark_status_if(
                        order.id, TransactionStatus.PAID, current=UNPAID_FINAL
                    )
                    if not changed:
                        raise ConflictError(
                            f"Transaction '{order.id}' changed status meanwhile",
                            code=ErrorCode.PAYMENT_ORDER_NOT_FULFILLABLE,
                        )
                    if order.purchase_discount_returned:
                        # handed back on cancel; a no-op once spent elsewhere
                        await self._user_repository.spend_purchase_discount(
                            order.user_id, order.discount_percent
                        )
                await self._event_publisher.publish(
                    TransactionFulfilledManuallyEvent(
                        actor=actor,
                        target=user,
                        order_id=order.id,
                        previous_status=order.status,
                        ip_address=data.client_ip,
                    )
                )
                await self._uow.after_commit(
                    partial(dispatch_fulfillment, self._purchase_dispatch, order)
                )
                logger.info(
                    f"{actor.log} Fulfilled transaction '{order.id}' ({order.status.value}) "
                    f"manually"
                )

        async with self._uow:
            order = await self._transaction_repository.get_by_id(data.transaction_id)
        return visible_transaction(actor, order, user)
