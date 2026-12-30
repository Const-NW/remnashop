from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audience.repository import AudienceRepository
from app.modules.promocodes.audience import PromocodeAudience
from app.modules.settings.repository import SettingsRepository


def make_audience(session: AsyncSession) -> PromocodeAudience:
    return PromocodeAudience(AudienceRepository(session), SettingsRepository(session))
