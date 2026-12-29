from collections.abc import Collection, Iterable
from datetime import datetime, tzinfo
from typing import Union

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.filters import in_ids
from app.core.db.models.ad_link import AdLink
from app.core.db.models.plan import Plan
from app.core.db.models.user import User
from app.modules.audience.conditions import audience_conditions
from app.modules.audience.dto import AudienceFiltersDto

_Reference = tuple[Union[type[Plan], type[AdLink], type[User]], Collection[int]]


async def any_missing(session: AsyncSession, references: Iterable[_Reference]) -> bool:
    for model, ids in references:
        unique = set(ids)
        if not unique:
            continue
        found = await session.scalar(
            select(func.count()).select_from(model).where(in_ids(model.id, unique))
        )
        if (found or 0) != len(unique):
            return True
    return False


class AudienceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def matches(
        self, audience: AudienceFiltersDto, user_id: int, now: datetime, zone: tzinfo
    ) -> bool:
        found = await self.session.scalar(
            select(User.id).where(User.id == user_id, *audience_conditions(audience, now, zone))
        )
        return found is not None

    async def has_missing_references(
        self, plan_ids: Collection[int], ad_link_ids: Collection[int]
    ) -> bool:
        return await any_missing(self.session, ((Plan, plan_ids), (AdLink, ad_link_ids)))
