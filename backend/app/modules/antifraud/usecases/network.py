from app.core.actor import Actor
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError, NotFoundError
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.modules.antifraud.network import NetworkReport, NetworkStore
from app.modules.users import UserDto


class GetNetworkReportUseCase(UseCase[None, NetworkReport]):
    required_permission = Permission.ANTIFRAUD_DETAIL_VIEW

    def __init__(self, network_store: NetworkStore) -> None:
        self._store = network_store

    async def _execute(self, actor: Actor, data: None) -> NetworkReport:
        PermissionPolicy.require(actor, Permission.ANTIFRAUD_VIEW)
        return await self._store.report()


class AcknowledgeNetworkIncidentUseCase(UseCase[str, None, UserDto]):
    required_permission = Permission.ANTIFRAUD_REVIEW

    def __init__(self, network_store: NetworkStore) -> None:
        self._store = network_store

    async def _execute(self, actor: UserDto, data: str) -> None:
        PermissionPolicy.require(actor, Permission.ANTIFRAUD_VIEW)
        PermissionPolicy.require(actor, Permission.ANTIFRAUD_DETAIL_VIEW)
        report = await self._store.report()
        if report.state != "ready" or report.data is None:
            raise ConflictError(
                "Network report is unavailable", code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_OPEN
            )
        if not any(x.id == data for x in report.data.items):
            raise NotFoundError("Unknown incident", code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_FOUND)
        await self._store.acknowledge(data, actor.id)
