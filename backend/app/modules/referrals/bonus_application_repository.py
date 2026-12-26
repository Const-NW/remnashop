from datetime import datetime
from typing import Optional, cast

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models.bonus_day_application import BonusDayApplication
from app.core.enums import BonusDayApplicationStatus
from app.modules.referrals.dto import BonusDayApplicationDto


class BonusDayApplicationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_dto(self, row: BonusDayApplication) -> BonusDayApplicationDto:
        return BonusDayApplicationDto.model_validate(row, from_attributes=True)

    async def find(self, key: str) -> Optional[BonusDayApplicationDto]:
        row = await self.session.get(BonusDayApplication, key, populate_existing=True)
        return self._to_dto(row) if row is not None else None

    async def create(
        self, *, key: str, user_id: int, subscription_id: int, days: int
    ) -> BonusDayApplicationDto:
        row = BonusDayApplication(
            key=key, user_id=user_id, subscription_id=subscription_id, days=days
        )
        self.session.add(row)
        await self.session.flush()
        return self._to_dto(row)

    async def has_pending(self, subscription_id: int) -> bool:
        stmt = select(BonusDayApplication.key).where(
            BonusDayApplication.subscription_id == subscription_id,
            BonusDayApplication.status == BonusDayApplicationStatus.PENDING,
        )
        return await self.session.scalar(stmt.limit(1)) is not None

    async def take_stale(self, before: datetime, *, now: datetime) -> list[BonusDayApplicationDto]:
        """Pending ones untouched since `before`, marked as touched now: two
        sweeps never take the same one."""
        rows = await self.session.scalars(
            update(BonusDayApplication)
            .where(
                BonusDayApplication.status == BonusDayApplicationStatus.PENDING,
                BonusDayApplication.updated_at < before,
            )
            .values(updated_at=now)
            .returning(BonusDayApplication)
        )
        return [self._to_dto(row) for row in rows]

    async def settle(self, key: str, status: BonusDayApplicationStatus) -> Optional[int]:
        """The current owner, only for the one call that closed a pending application."""
        owner_id: Optional[int] = await self.session.scalar(
            update(BonusDayApplication)
            .where(
                BonusDayApplication.key == key,
                BonusDayApplication.status == BonusDayApplicationStatus.PENDING,
            )
            .values(status=status)
            .returning(BonusDayApplication.user_id)
        )
        return owner_id

    async def delete_settled(self, before: datetime) -> int:
        # the rest are debited days still to be finished, by the sweep or by an admin
        result = await self.session.execute(
            delete(BonusDayApplication).where(
                BonusDayApplication.status.in_(
                    (BonusDayApplicationStatus.DONE, BonusDayApplicationStatus.REFUNDED)
                ),
                BonusDayApplication.updated_at < before,
            )
        )
        return cast(CursorResult, result).rowcount
