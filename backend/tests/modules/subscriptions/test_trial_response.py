from app.core.enums import Locale, PlanType
from app.modules.plans import PlanDto
from app.modules.subscriptions.api.schemas import TrialResponse
from app.modules.subscriptions.dto import GetAvailableTrialDto


def test_trial_response_carries_the_plan_limits() -> None:
    plan = PlanDto(
        id=1, public_code="trial", name="Trial", type=PlanType.BOTH, traffic_limit=5, device_limit=2
    )

    offered = TrialResponse.from_dto(
        GetAvailableTrialDto(plan=plan, is_trial_available=True), locale=Locale.EN
    )
    absent = TrialResponse.from_dto(
        GetAvailableTrialDto(plan=None, is_trial_available=False), locale=Locale.EN
    )

    assert (offered.traffic_limit, offered.device_limit) == (5, 2)
    # not 0, which would read as unlimited
    assert (absent.traffic_limit, absent.device_limit) == (None, None)
