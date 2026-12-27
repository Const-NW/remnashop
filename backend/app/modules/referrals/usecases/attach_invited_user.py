from functools import partial

from loguru import logger

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError
from app.core.ports import EventPublisher
from app.core.security.permissions import Permission
from app.core.usecase import UseCase
from app.modules.referrals.dispatch import ApplyBonusDaysDispatch, AssignReferralRewardsDispatch
from app.modules.referrals.dto import AttachInvitedUserDto, InvitedUserLinkDto
from app.modules.referrals.events import InvitedUserLinkChangedEvent
from app.modules.referrals.linking import (
    current_link_for_attach,
    edge_level,
    link_parties,
    reward_invitee,
    unrewarded_past_payments,
)
from app.modules.referrals.repository import ReferralRepository
from app.modules.transactions import TransactionRepository
from app.modules.users import UserRepository


class AttachInvitedUserUseCase(UseCase[AttachInvitedUserDto, None]):
    required_permission = Permission.REFERRALS_INVITED_ATTACH

    def __init__(
        self,
        referral_repository: ReferralRepository,
        user_repository: UserRepository,
        transaction_repository: TransactionRepository,
        uow: UnitOfWork,
        event_publisher: EventPublisher,
        assign_rewards_dispatch: AssignReferralRewardsDispatch,
        apply_bonus_days_dispatch: ApplyBonusDaysDispatch,
    ) -> None:
        self._referral_repository = referral_repository
        self._user_repository = user_repository
        self._uow = uow
        self._transaction_repository = transaction_repository
        self._event_publisher = event_publisher
        self._assign_rewards_dispatch = assign_rewards_dispatch
        self._apply_bonus_days_dispatch = apply_bonus_days_dispatch

    async def _execute(self, actor: Actor, data: AttachInvitedUserDto) -> None:
        async with self._uow:
            referrer, user = await link_parties(
                self._user_repository,
                actor,
                InvitedUserLinkDto(referrer_id=data.referrer_id, referred_id=data.referred_id),
                for_update=True,
            )
            settings = await self._referral_repository.get_settings()
            edge = await current_link_for_attach(
                self._referral_repository, settings, referrer, user
            )
            # a link whose referrer was deleted is free to take
            if edge is not None and edge.referrer_id is not None and not data.reassign:
                raise ConflictError(
                    f"User '{user.id}' already has a referrer",
                    code=ErrorCode.REFERRER_ALREADY_SET,
                )
            level = await edge_level(self._referral_repository, referrer.id, settings.max_level)
            # a new link, not the old one moved: rewards stay with the edge that
            # earned them, so the new referrer's totals and reversals skip them
            if edge is not None:
                await self._referral_repository.delete_referral(edge.id)
            await self._referral_repository.create_referral(
                referrer_id=referrer.id, referred_id=user.id, level=level
            )
            await self._referral_repository.relevel_downline(
                user.id, base_level=level, max_level=settings.max_level
            )
            payments = (
                await unrewarded_past_payments(
                    self._referral_repository, self._transaction_repository, user.id
                )
                if data.reward_past_payments and settings.enabled
                else []
            )
            for payment in payments:
                await self._uow.after_commit(
                    partial(
                        self._assign_rewards_dispatch.kiq,
                        user_id=payment.user_id,
                        subscription_id=payment.subscription_id,
                        is_new_purchase=payment.is_new_purchase,
                        payment_key=payment.payment_key,
                    )
                )
            rewarded = (
                data.reward_invitee and settings.enabled and settings.invitee_reward_amount > 0
            )
            if rewarded:
                await reward_invitee(
                    self._user_repository,
                    self._event_publisher,
                    self._uow,
                    self._apply_bonus_days_dispatch,
                    user,
                    settings,
                )
            await self._event_publisher.publish(
                InvitedUserLinkChangedEvent(
                    actor=actor,
                    target=user,
                    action="attach",
                    referrer_id=referrer.id,
                    previous_referrer_id=edge.referrer_id if edge is not None else None,
                    invitee_rewarded=rewarded,
                    past_payments_rewarded=len(payments),
                )
            )
        logger.info(f"{actor.log} Attached user '{user.id}' to referrer '{referrer.id}'")
