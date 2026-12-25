from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.db.filters import disabled_by_expiry
from app.core.db.models import (
    AntifraudIncident,
    AntifraudSettings,
    AntifraudTrialDevice,
    Subscription,
    User,
)
from app.core.db.models.blacklist_settings import BlacklistSettings
from app.core.db.singleton import SINGLETON_ID, get_or_create_singleton
from app.core.enums import Role, SubscriptionStatus
from app.core.error_codes import ErrorCode
from app.core.exceptions import NotFoundError
from app.core.utils.time import datetime_now
from app.modules.antifraud.dto import (
    AntifraudAction,
    AntifraudFailure,
    AntifraudIncidentDto,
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

    async def trial_policy_active(self) -> bool:
        row = await self._session.get(BlacklistSettings, SINGLETON_ID, populate_existing=True)
        return bool(row and row.trial_device_block_enabled)

    async def get_settings(self) -> AntifraudSettingsDto:
        row = await self._session.get(AntifraudSettings, SINGLETON_ID, populate_existing=True)
        guard = await self._session.get(BlacklistSettings, SINGLETON_ID, populate_existing=True)
        device_action = (
            guard.trial_device_action if guard and guard.trial_device_block_enabled else None
        )
        return AntifraudSettingsDto(
            enabled=device_action is not None or bool(row and row.enabled),
            notify_customer=row.notify_customer if row else True,
            action=AntifraudAction(row.action)
            if row and device_action is None
            else AntifraudAction.OBSERVE,
            trial_device_action=device_action,
        )

    async def save_settings(self, data: AntifraudSettingsDto) -> None:
        # Persist both workers' configuration in the same transaction.
        guard = await get_or_create_singleton(self._session, BlacklistSettings, SINGLETON_ID)
        guard.trial_device_block_enabled = data.trial_device_action is not None
        if data.trial_device_action is not None:
            guard.trial_device_action = data.trial_device_action
        await self._session.flush()
        statement = insert(AntifraudSettings).values(
            id=SINGLETON_ID,
            enabled=data.enabled,
            action=data.action,
            notify_customer=data.notify_customer,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[AntifraudSettings.id],
                set_={
                    "enabled": data.enabled,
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
            .order_by(previous.subscription_id)
            .limit(1)
            .lateral()
        )
        statement = (
            select(
                device.subscription_id,
                Subscription.user_id,
                prior_match.c.owner_id.label("previous_user_id"),
                (
                    # A historical manual import must not exempt future trials.
                    func.coalesce(prior_match.c.reviewed_until >= device.first_seen_at, False)
                    | device.reviewed_until.is_not(None)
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
                Subscription.status.in_([SubscriptionStatus.ACTIVE, SubscriptionStatus.DISABLED]),
                ~disabled_by_expiry(),
                Subscription.expire_at > now,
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
            .order_by(device.subscription_id, device.first_seen_at, device.fingerprint)
            .limit(limit)
        )
        return [
            RepeatedTrialDto(**row) for row in (await self._session.execute(statement)).mappings()
        ]

    async def add_incident(
        self, evidence: RepeatedTrialDto, action: AntifraudAction
    ) -> Optional[int]:
        if evidence.observe_only:
            action = AntifraudAction.OBSERVE
        fields = asdict(evidence)
        fields.pop("observe_only")
        automatic = action is not AntifraudAction.OBSERVE
        return await self._session.scalar(
            insert(AntifraudIncident)
            .values(
                **fields,
                automatic=automatic,
                status=AntifraudStatus.PENDING if automatic else AntifraudStatus.OPEN,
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

    async def save_review(
        self,
        incident_id: int,
        *,
        status: AntifraudStatus,
        action: Optional[AntifraudAction],
        reviewed_by_id: int,
        reviewed_at: datetime,
        note: Optional[str],
    ) -> AntifraudIncidentDto:
        return await self._update(
            incident_id,
            status=status,
            action=action,
            reviewed_by_id=reviewed_by_id,
            reviewed_at=reviewed_at,
            review_note=note,
            automatic=False,
            failure=None,
            action_attempts=0,
            action_due_at=None,
        )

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
