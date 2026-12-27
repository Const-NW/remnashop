from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import case, func, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.db.filters import expired_subscription
from app.core.db.models import (
    AntifraudIncident,
    AntifraudSettings,
    AntifraudTrialDevice,
    Subscription,
    Transaction,
    User,
)
from app.core.db.singleton import SINGLETON_ID
from app.core.enums import Role, SubscriptionStatus, TransactionStatus
from app.core.error_codes import ErrorCode
from app.core.exceptions import NotFoundError
from app.core.utils.time import datetime_now
from app.modules.antifraud.dto import (
    AntifraudAccount,
    AntifraudAction,
    AntifraudFailure,
    AntifraudIncidentDto,
    AntifraudPayment,
    AntifraudSettingsDto,
    AntifraudStatus,
    ListAntifraudIncidentsDto,
    RepeatedTrialDto,
    TrialDeviceDto,
)


class AntifraudRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _to_dto(self, row: AntifraudIncident) -> AntifraudIncidentDto:
        return AntifraudIncidentDto.model_validate(row, from_attributes=True)

    async def get_settings(self, *, lock: bool = False) -> AntifraudSettingsDto:
        row = await self._session.get(
            AntifraudSettings, SINGLETON_ID, populate_existing=True, with_for_update=lock
        )
        if row is None:
            return AntifraudSettingsDto()
        return AntifraudSettingsDto(
            enabled=row.enabled,
            notify_customer=row.notify_customer,
            action=AntifraudAction(row.action),
            window_days=row.window_days,
            policy_since=row.policy_since,
        )

    async def save_settings(self, data: AntifraudSettingsDto) -> None:
        statement = insert(AntifraudSettings).values(
            id=SINGLETON_ID,
            policy_since=datetime_now(),
            enabled=data.enabled,
            window_days=data.window_days,
            action=data.action,
            notify_customer=data.notify_customer,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[AntifraudSettings.id],
                set_={
                    # Notification preferences do not change enforcement eligibility.
                    "policy_since": case(
                        (
                            or_(
                                AntifraudSettings.window_days != statement.excluded.window_days,
                                AntifraudSettings.enabled != statement.excluded.enabled,
                                AntifraudSettings.action != statement.excluded.action,
                            ),
                            statement.excluded.policy_since,
                        ),
                        else_=AntifraudSettings.policy_since,
                    ),
                    "enabled": data.enabled,
                    "window_days": data.window_days,
                    "notify_customer": data.notify_customer,
                    "action": data.action,
                    "updated_at": func.now(),
                },
            )
        )

    async def scan_offset(self) -> int:
        return (
            await self._session.scalar(
                select(AntifraudSettings.scan_offset).where(AntifraudSettings.id == SINGLETON_ID)
            )
            or 0
        )

    async def set_scan_offset(self, offset: int) -> None:
        await self._session.execute(
            update(AntifraudSettings)
            .where(AntifraudSettings.id == SINGLETON_ID)
            .values(scan_offset=offset)
        )

    async def record_devices(
        self, devices: Sequence[TrialDeviceDto], *, manual: bool = False
    ) -> None:
        # A panel scan and a webhook can observe the same binding in either order.
        # Keep the original observation even if the device has since been reattached.
        unique: dict[tuple[int, str], TrialDeviceDto] = {}
        for device in devices:
            key = (device.subscription_id, device.fingerprint)
            existing = unique.get(key)
            if existing is None or device.first_seen_at < existing.first_seen_at:
                unique[key] = device
        if not unique:
            return
        owners = dict(
            (
                await self._session.execute(
                    select(Subscription.id, Subscription.user_id).where(
                        Subscription.id.in_({key[0] for key in unique})
                    )
                )
            )
            .tuples()
            .all()
        )
        cutoff = datetime_now() if manual else None
        values = [
            dict(asdict(unique[key]), owner_id=owners[key[0]], reviewed_until=cutoff)
            for key in sorted(unique)
            if key[0] in owners
        ]
        if not values:
            return
        statement = insert(AntifraudTrialDevice).values(values)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    AntifraudTrialDevice.subscription_id,
                    AntifraudTrialDevice.fingerprint,
                ],
                set_={
                    "first_seen_at": func.least(
                        statement.excluded.first_seen_at, AntifraudTrialDevice.first_seen_at
                    ),
                    "reviewed_until": func.greatest(
                        AntifraudTrialDevice.reviewed_until, statement.excluded.reviewed_until
                    ),
                },
                where=or_(
                    statement.excluded.first_seen_at < AntifraudTrialDevice.first_seen_at,
                    statement.excluded.reviewed_until.is_not(None),
                ),
            )
        )

    async def list_repeated_trials(self, now: datetime, limit: int) -> list[RepeatedTrialDto]:
        device = AntifraudTrialDevice
        previous = aliased(AntifraudTrialDevice)
        previous_subscription = aliased(Subscription)
        previous_user = aliased(User)
        cutoff = (
            select(AntifraudSettings.policy_since)
            .where(AntifraudSettings.id == SINGLETON_ID)
            .scalar_subquery()
        )
        historical = (
            (Subscription.expire_at <= now)
            | expired_subscription()
            | (Subscription.status == SubscriptionStatus.DELETED)
        )
        prior_match = (
            select(
                previous_subscription.id.label("subscription_id"),
                previous.first_seen_at,
                previous.owner_id,
                previous.reviewed_until,
            )
            .outerjoin(previous_subscription, previous_subscription.id == previous.subscription_id)
            .join(previous_user, previous_user.id == previous.owner_id)
            .where(
                previous.fingerprint == device.fingerprint,
                previous.subscription_id < device.subscription_id,
                previous.owner_id != Subscription.user_id,
                or_(
                    previous_subscription.id.is_(None),
                    (previous_subscription.user_id == previous.owner_id)
                    & (previous_subscription.remnawave_user_id != Subscription.remnawave_user_id),
                ),
                previous_user.is_review_account.is_(False),
                previous_user.trial_device_exempt.is_(False),
                previous_user.role == Role.USER,
                previous_user.deleted_at.is_(None),
            )
            .order_by(
                case(
                    (
                        (previous.first_seen_at < device.first_seen_at)
                        & previous_subscription.is_trial.is_(True)
                        & (previous_subscription.user_id == previous.owner_id),
                        0,
                    ),
                    else_=1,
                ),
                previous.first_seen_at.desc(),
                previous.subscription_id,
            )
            .limit(1)
            .lateral()
        )
        statement = (
            select(
                device.subscription_id,
                Subscription.user_id,
                prior_match.c.owner_id.label("previous_user_id"),
                historical.label("historical"),
                (
                    # A historical manual import must not exempt future trials.
                    func.coalesce(prior_match.c.reviewed_until >= device.first_seen_at, False)
                    | device.reviewed_until.is_not(None)
                    | func.coalesce(device.first_seen_at < cutoff, True)
                    | User.is_blocked
                    | (Subscription.status != SubscriptionStatus.ACTIVE)
                    | prior_match.c.subscription_id.is_(None)
                ).label("observe_only"),
                prior_match.c.subscription_id.label("previous_subscription_id"),
                device.fingerprint,
                device.first_seen_at,
                prior_match.c.first_seen_at.label("previous_seen_at"),
            )
            .select_from(device)
            .join(Subscription, Subscription.id == device.subscription_id)
            .join(User, User.id == Subscription.user_id)
            .join(prior_match, true())
            .where(
                Subscription.is_trial.is_(True),
                User.role == Role.USER,
                User.deleted_at.is_(None),
                device.owner_id == Subscription.user_id,
                User.trial_device_exempt.is_(False),
                User.is_review_account.is_(False),
                ~select(AntifraudIncident.id)
                .where(AntifraudIncident.subscription_id == device.subscription_id)
                .exists(),
            )
            .distinct(device.subscription_id)
            .order_by(
                device.subscription_id,
                prior_match.c.subscription_id.is_(None),
                (prior_match.c.first_seen_at >= device.first_seen_at),
                prior_match.c.first_seen_at.desc(),
                device.first_seen_at,
                device.fingerprint,
            )
            .limit(limit)
        )
        return [
            RepeatedTrialDto(**row) for row in (await self._session.execute(statement)).mappings()
        ]

    async def add_incident(
        self, evidence: RepeatedTrialDto, action: AntifraudAction
    ) -> Optional[int]:
        if evidence.observe_only or evidence.historical:
            action = AntifraudAction.OBSERVE
        fields = asdict(evidence)
        fields.pop("observe_only")
        fields.pop("historical")
        automatic = action is not AntifraudAction.OBSERVE
        return await self._session.scalar(
            insert(AntifraudIncident)
            .values(
                **fields,
                automatic=automatic,
                status=AntifraudStatus.HISTORICAL
                if evidence.historical
                else AntifraudStatus.PENDING
                if automatic
                else AntifraudStatus.OPEN,
                action=action if automatic else None,
            )
            .on_conflict_do_nothing(index_elements=[AntifraudIncident.subscription_id])
            .returning(AntifraudIncident.id)
        )

    async def list_incidents(
        self, data: ListAntifraudIncidentsDto
    ) -> tuple[list[AntifraudIncidentDto], int]:
        filters = [AntifraudIncident.status == data.status] if data.status is not None else []
        total = await self._session.scalar(
            select(func.count()).select_from(AntifraudIncident).where(*filters)
        )
        rows = await self._session.scalars(
            select(AntifraudIncident)
            .where(*filters)
            .order_by(AntifraudIncident.id.desc())
            .offset((data.page - 1) * data.page_size)
            .limit(data.page_size)
        )
        return [self._to_dto(row) for row in rows], total or 0

    async def get_by_id(
        self, incident_id: int, *, for_update: bool = False
    ) -> AntifraudIncidentDto:
        row = await self._session.get(
            AntifraudIncident, incident_id, with_for_update=for_update, populate_existing=True
        )
        if row is None:
            raise NotFoundError(
                f"Antifraud incident '{incident_id}' not found",
                code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_FOUND,
            )
        return self._to_dto(row)

    async def valid_history(self, incident: AntifraudIncidentDto) -> bool:
        if incident.previous_user_id is None or incident.previous_user_id == incident.user_id:
            return False
        previous = await self._session.scalar(
            select(Subscription)
            .join(User, User.id == Subscription.user_id)
            .where(
                Subscription.id == incident.previous_subscription_id,
                Subscription.user_id == incident.previous_user_id,
                Subscription.is_trial.is_(True),
                User.deleted_at.is_(None),
                User.role == Role.USER,
                User.is_review_account.is_(False),
                User.trial_device_exempt.is_(False),
            )
            .with_for_update()
        )
        # Payment protection is shared by all paths in BlockTrialDeviceUseCase.
        return previous is not None

    async def account_history(
        self, incident: AntifraudIncidentDto, *, include_payments: bool
    ) -> list[AntifraudAccount]:
        # One case per trial. Include peers on every shared device without exposing raw HWIDs.
        device = AntifraudTrialDevice
        target = aliased(AntifraudTrialDevice)
        fingerprints = select(target.fingerprint).where(
            target.subscription_id == incident.subscription_id, target.owner_id == incident.user_id
        )
        owners = set(
            await self._session.scalars(
                select(device.owner_id)
                .join(User, User.id == device.owner_id)
                .outerjoin(Subscription, Subscription.id == device.subscription_id)
                .where(
                    device.fingerprint.in_(fingerprints),
                    User.role == Role.USER,
                    User.deleted_at.is_(None),
                    User.is_review_account.is_(False),
                    or_(Subscription.id.is_(None), Subscription.user_id == device.owner_id),
                )
            )
        )
        if not owners:
            return []
        days: dict[int, list[int]] = {uid: [] for uid in owners}
        trials = await self._session.execute(
            select(Subscription.user_id, Subscription.plan_snapshot["duration_days"].astext).where(
                Subscription.user_id.in_(owners), Subscription.is_trial.is_(True)
            )
        )
        for uid, duration in trials:
            days[uid].append(int(duration) if duration and duration.isdecimal() else 0)
        payments: dict[int, list[AntifraudPayment]] = {uid: [] for uid in owners}
        if include_payments:
            rows = await self._session.execute(
                select(
                    Transaction.user_id,
                    Transaction.paid_at,
                    Transaction.final_price,
                    Transaction.currency,
                    Transaction.status,
                )
                .where(
                    Transaction.user_id.in_(owners),
                    Transaction.is_test.is_(False),
                    Transaction.final_price > 0,
                    Transaction.paid_at.is_not(None),
                    Transaction.status.in_([TransactionStatus.PAID, TransactionStatus.REFUNDED]),
                )
                .order_by(Transaction.paid_at.desc(), Transaction.id.desc())
            )
            for owner, paid_at, amount, currency, status in rows:
                if paid_at is not None:
                    payments[owner].append(
                        AntifraudPayment(
                            paid_at=paid_at,
                            amount=str(amount),
                            currency=currency.value,
                            refunded=status == TransactionStatus.REFUNDED,
                        )
                    )
        return [
            AntifraudAccount(
                user_id=uid,
                trials=len(days[uid]),
                free_days=sum(days[uid]) if days[uid] and all(days[uid]) else None,
                payments=payments[uid] if include_payments else None,
            )
            for uid in sorted(owners, key=lambda uid: (uid != incident.user_id, uid))
        ]

    async def save_review(
        self,
        incident_id: int,
        *,
        status: AntifraudStatus,
        action: Optional[AntifraudAction],
        reviewed_by_id: int,
        reviewed_at: datetime,
        release_hold_at: Optional[datetime] = None,
        note: Optional[str],
    ) -> AntifraudIncidentDto:
        result = await self._update(
            incident_id,
            status=status,
            action=action,
            reviewed_by_id=reviewed_by_id,
            reviewed_at=reviewed_at,
            release_hold_at=release_hold_at,
            review_note=note,
            automatic=False,
            failure=None,
            action_attempts=0,
            action_due_at=None,
        )
        return result

    async def finish_action(
        self, incident_id: int, status: AntifraudStatus, failure: Optional[AntifraudFailure]
    ) -> None:
        await self._update(incident_id, status=status, failure=failure, action_due_at=None)

    async def defer_action(self, incident_id: int, attempts: int, due_at: datetime) -> None:
        await self._update(incident_id, action_attempts=attempts, action_due_at=due_at)

    async def _update(self, incident_id: int, **fields: Any) -> AntifraudIncidentDto:
        row = (
            await self._session.scalars(
                update(AntifraudIncident)
                .where(AntifraudIncident.id == incident_id)
                .values(**fields)
                .returning(AntifraudIncident)
            )
        ).one()
        if row.status in (AntifraudStatus.DISMISSED, AntifraudStatus.CONFIRMED):
            await self._session.execute(
                update(User)
                .where(
                    User.id == row.user_id,
                    User.trial_device_block_id == row.subscription_id,
                    User.is_blocked.is_(False),
                )
                .values(trial_device_block_id=None, trial_device_matches=None)
            )
        return self._to_dto(row)

    async def list_pending_actions(self, now: datetime, limit: int) -> list[int]:
        rows = await self._session.scalars(
            select(AntifraudIncident.id)
            .where(
                AntifraudIncident.status == AntifraudStatus.PENDING,
                or_(
                    AntifraudIncident.action_due_at.is_(None),
                    AntifraudIncident.action_due_at <= now,
                ),
            )
            .order_by(AntifraudIncident.id)
            .limit(limit)
        )
        return list(rows)
