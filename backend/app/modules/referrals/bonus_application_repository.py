from datetime import datetime
from typing import Optional, cast

from sqlalchemy import CursorResult, delete, update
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

    async def settle(self, key: str, status: BonusDayApplicationStatus) -> bool:
        """True only for the one call that closed a pending application."""
        result = await self.session.execute(
            update(BonusDayApplication)
            .where(
                BonusDayApplication.key == key,
                BonusDayApplication.status == BonusDayApplicationStatus.PENDING,
            )
            .values(status=status)
        )
        return cast(CursorResult, result).rowcount > 0

    async def delete_settled(self, before: datetime) -> int:
        # a pending one is debited days an admin may still have to finish
        result = await self.session.execute(
            delete(BonusDayApplication).where(
                BonusDayApplication.status != BonusDayApplicationStatus.PENDING,
                BonusDayApplication.updated_at < before,
            )
        )
        return cast(CursorResult, result).rowcount
