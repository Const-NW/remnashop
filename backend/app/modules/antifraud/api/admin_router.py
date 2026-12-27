from typing import Annotated, Optional

from dishka import FromDishka
from dishka.integrations.fastapi import inject
from fastapi import APIRouter, Depends, Query, Response
from fastapi import status as http_status

from app.api.dependencies.admin import require_admin, require_admin_user
from app.api.errors import error_responses
from app.core.actor import Actor
from app.core.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.modules.antifraud.api.schemas import (
    AntifraudIncidentPageResponse,
    AntifraudIncidentResponse,
    AntifraudScanStatusResponse,
    AntifraudSettingsRequest,
    AntifraudSettingsResponse,
    ReviewAntifraudIncidentRequest,
)
from app.modules.antifraud.dto import (
    AntifraudSettingsDto,
    AntifraudStatus,
    ListAntifraudIncidentsDto,
    ReviewAntifraudIncidentDto,
)
from app.modules.antifraud.network import NetworkReport
from app.modules.antifraud.usecases import (
    AcknowledgeNetworkIncidentUseCase,
    GetAntifraudIncidentUseCase,
    GetAntifraudScanUseCase,
    GetAntifraudSettingsUseCase,
    GetGuardUseCase,
    GetNetworkReportUseCase,
    ListAntifraudIncidentsUseCase,
    ReviewAntifraudIncidentUseCase,
    StartAntifraudScanUseCase,
    UpdateAntifraudSettingsUseCase,
    UpdateGuardUseCase,
)
from app.modules.antifraud.usecases.fail2ban import GuardCommand, GuardReport
from app.modules.users import UserDto

router = APIRouter(prefix="/antifraud", tags=["antifraud"])


@router.get("/scan", response_model=AntifraudScanStatusResponse, responses=error_responses())
@inject
async def get_antifraud_scan(
    use_case: FromDishka[GetAntifraudScanUseCase],
    actor: Actor = Depends(require_admin),
) -> AntifraudScanStatusResponse:
    return AntifraudScanStatusResponse.model_validate(await use_case(actor), from_attributes=True)


@router.post(
    "/actions/scan",
    response_model=AntifraudScanStatusResponse,
    status_code=http_status.HTTP_202_ACCEPTED,
    responses=error_responses(),
)
@inject
async def start_antifraud_scan(
    use_case: FromDishka[StartAntifraudScanUseCase],
    actor: UserDto = Depends(require_admin_user),
) -> AntifraudScanStatusResponse:
    return AntifraudScanStatusResponse.model_validate(await use_case(actor), from_attributes=True)


@router.get("/incidents", response_model=AntifraudIncidentPageResponse)
@inject
async def list_antifraud_incidents(
    use_case: FromDishka[ListAntifraudIncidentsUseCase],
    actor: Actor = Depends(require_admin),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    status: Optional[AntifraudStatus] = None,
) -> AntifraudIncidentPageResponse:
    items, total = await use_case(
        actor, ListAntifraudIncidentsDto(page=page, page_size=page_size, status=status)
    )
    return AntifraudIncidentPageResponse(
        items=[
            AntifraudIncidentResponse.model_validate(item, from_attributes=True) for item in items
        ],
        total=total,
    )


@router.get(
    "/incidents/{incident_id:int}",
    response_model=AntifraudIncidentResponse,
    responses=error_responses(404),
)
@inject
async def get_antifraud_incident(
    incident_id: int,
    use_case: FromDishka[GetAntifraudIncidentUseCase],
    actor: Actor = Depends(require_admin),
) -> AntifraudIncidentResponse:
    return AntifraudIncidentResponse.model_validate(
        await use_case(actor, incident_id), from_attributes=True
    )


@router.post(
    "/incidents/{incident_id:int}/actions/review",
    response_model=AntifraudIncidentResponse,
    responses=error_responses(404, 409),
)
@inject
async def review_antifraud_incident(
    incident_id: int,
    payload: ReviewAntifraudIncidentRequest,
    use_case: FromDishka[ReviewAntifraudIncidentUseCase],
    actor: UserDto = Depends(require_admin_user),
) -> AntifraudIncidentResponse:
    result = await use_case(
        actor,
        ReviewAntifraudIncidentDto(
            incident_id=incident_id, decision=payload.decision, note=payload.note
        ),
    )
    return AntifraudIncidentResponse.model_validate(result, from_attributes=True)


@router.get("/settings", response_model=AntifraudSettingsResponse)
@inject
async def get_antifraud_settings(
    use_case: FromDishka[GetAntifraudSettingsUseCase],
    actor: Actor = Depends(require_admin),
) -> AntifraudSettingsResponse:
    return AntifraudSettingsResponse.model_validate(await use_case(actor), from_attributes=True)


@router.put("/settings", response_model=AntifraudSettingsResponse)
@inject
async def update_antifraud_settings(
    payload: AntifraudSettingsRequest,
    use_case: FromDishka[UpdateAntifraudSettingsUseCase],
    actor: UserDto = Depends(require_admin_user),
) -> AntifraudSettingsResponse:
    saved = await use_case(
        actor,
        AntifraudSettingsDto(
            enabled=payload.enabled,
            action=payload.action,
            notify_customer=payload.notify_customer,
            window_days=payload.window_days,
        ),
    )
    return AntifraudSettingsResponse.model_validate(saved, from_attributes=True)


@router.get("/network", response_model=NetworkReport, responses=error_responses())
@inject
async def network_report(
    response: Response,
    use_case: FromDishka[GetNetworkReportUseCase],
    actor: Actor = Depends(require_admin),
) -> NetworkReport:
    response.headers["Cache-Control"] = "private, no-store"
    return await use_case(actor)


@router.post(
    "/network/{incident_id}/actions/acknowledge",
    status_code=http_status.HTTP_204_NO_CONTENT,
    responses=error_responses(404, 409),
)
@inject
async def acknowledge_network_incident(
    incident_id: str,
    use_case: FromDishka[AcknowledgeNetworkIncidentUseCase],
    actor: UserDto = Depends(require_admin_user),
) -> None:
    await use_case(actor, incident_id)


@router.get("/guard", response_model=GuardReport, responses=error_responses(409))
@inject
async def get_guard(
    response: Response,
    use_case: FromDishka[GetGuardUseCase],
    actor: UserDto = Depends(require_admin_user),
) -> GuardReport:
    response.headers["Cache-Control"] = "private, no-store"
    return await use_case(actor)


@router.put("/guard", response_model=GuardReport, responses=error_responses(409))
@inject
async def update_guard(
    payload: GuardCommand,
    use_case: FromDishka[UpdateGuardUseCase],
    actor: UserDto = Depends(require_admin_user),
) -> GuardReport:
    return await use_case(actor, payload)
