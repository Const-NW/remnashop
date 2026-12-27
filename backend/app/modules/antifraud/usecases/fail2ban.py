import asyncio
import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress, ValidationError

from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.modules.users import UserDto

_SOCKET = Path("/run/remnashop-guard/control.sock")


class GuardPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["observe", "enforce"]
    threshold: int = Field(ge=3, le=50)
    window: int = Field(ge=10, le=600)
    durations: list[int] = Field(min_length=3, max_length=3)
    allow: list[IPvAnyAddress] = Field(max_length=128)


class GuardCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    policy: Optional[GuardPolicy] = None
    release: Optional[IPvAnyAddress] = None


class GuardEntry(BaseModel):
    ip: IPvAnyAddress
    at: int
    until: int
    reason: Literal["python", "scanner", "release", "external", "policy", "failure"]
    simulated: bool
    actor: int


class GuardAccount(BaseModel):
    user_id: int = Field(gt=0)
    status: str = Field(pattern="^[A-Z_]{1,32}$")
    seen: int = Field(gt=0)


class GuardReport(BaseModel):
    revision: int
    policy: GuardPolicy
    armed: bool
    active: list[GuardEntry]
    history: list[GuardEntry]
    last_event: int
    accounts: dict[str, list[GuardAccount]]
    metrics: dict[str, int]


async def _call(actor: UserDto, command: Optional[GuardCommand]) -> GuardReport:
    PermissionPolicy.require(actor, Permission.ANTIFRAUD_VIEW)
    PermissionPolicy.require(actor, Permission.ANTIFRAUD_DETAIL_VIEW)
    PermissionPolicy.require(actor, Permission.ANTIFRAUD_SETTINGS_VIEW)
    try:
        async with asyncio.timeout(12):
            reader, writer = await asyncio.open_unix_connection(str(_SOCKET), limit=524288)
            try:
                payload = {
                    "actor": actor.id,
                    "details": all(
                        PermissionPolicy.has_permission(actor, permission)
                        for permission in (
                            Permission.USERS_VIEW,
                            Permission.USERS_DETAIL_VIEW,
                            Permission.SUBSCRIPTIONS_VIEW,
                            Permission.SUBSCRIPTIONS_DETAIL_VIEW,
                        )
                    ),
                    "command": command.model_dump(mode="json") if command else None,
                }
                writer.write(json.dumps(payload).encode() + b"\n")
                await writer.drain()
                return GuardReport.model_validate_json(await reader.readline())
            finally:
                writer.close()
                await writer.wait_closed()
    except (OSError, ValidationError, ValueError) as exc:
        raise ConflictError(
            "Guard unavailable or changed", code=ErrorCode.ANTIFRAUD_INCIDENT_NOT_OPEN
        ) from exc


class GetGuardUseCase(UseCase[None, GuardReport, UserDto]):
    # Raw IPs are restricted to human policy managers.
    required_permission = Permission.ANTIFRAUD_SETTINGS_MANAGE

    async def _execute(self, actor: UserDto, data: None) -> GuardReport:
        return await _call(actor, None)


class UpdateGuardUseCase(UseCase[GuardCommand, GuardReport, UserDto]):
    required_permission = Permission.ANTIFRAUD_SETTINGS_MANAGE

    async def _execute(self, actor: UserDto, data: GuardCommand) -> GuardReport:
        PermissionPolicy.require(actor, Permission.ANTIFRAUD_ENFORCE)
        return await _call(actor, data)
