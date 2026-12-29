from loguru import logger

from app.core.db.uow import UnitOfWork
from app.core.enums import PurchaseChannel
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.core.utils.time import datetime_now
from app.modules.transactions.ports import RecurringCheckout
from app.modules.transactions.repository import TransactionRepository
from app.modules.transactions.usecases._unpaid_orders import (
    cancel_unpaid_order,
    checked_with_gateway,
)
from app.modules.transactions.usecases.check_transaction_payment import (
    CheckTransactionPaymentUseCase,
)
from app.modules.users import UserDto, UserRepository


class ReleaseUnpaidBotOrdersUseCase(UseCase[None, None, UserDto]):
    """The bot creates an order as soon as its confirm window opens, so one the customer
    walked away from must not hold their discount, trial or subscription slot. A payment
    arriving for it later is settled as for an expired one."""

    required_permission = Permission.PUBLIC

    def __init__(
        self,
        transaction_repository: TransactionRepository,
        user_repository: UserRepository,
        recurring_checkout: RecurringCheckout,
        check_payment_use_case: CheckTransactionPaymentUseCase,
        uow: UnitOfWork,
    ) -> None:
        self._transaction_repository = transaction_repository
        self._user_repository = user_repository
        self._recurring_checkout = recurring_checkout
        self._check_payment_use_case = check_payment_use_case
        self._uow = uow

    async def _execute(self, actor: UserDto, data: None) -> None:
        async with self._uow:
            unpaid = await self._transaction_repository.list_unpaid_order_ids(
                actor.id, datetime_now(), channel=PurchaseChannel.BOT
            )
        for order_id in await checked_with_gateway(unpaid, self._check_payment_use_case):
            async with self._uow:
                order = await cancel_unpaid_order(
                    order_id,
                    actor.id,
                    PurchaseChannel.BOT,
                    transaction_repository=self._transaction_repository,
                    user_repository=self._user_repository,
                    recurring_checkout=self._recurring_checkout,
                )
            if order is not None:
                logger.info(f"{actor.log} Left unpaid order '{order_id}', canceled")
