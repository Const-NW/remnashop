"""Versioned, bounded input from an optional external observer."""

import asyncio
import os
import stat
import time
from pathlib import Path
from typing import Final, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis

from app.core.constants import REDIS_KEY_PREFIX, TTL_30D

_DIRECTORY: Final = Path("/run/remnashop-antifraud")
_MAX_SIZE: Final = 512 * 1024
_PREFIX: Final = f"{REDIS_KEY_PREFIX}antifraud:seen:"
_MAX_FUTURE: Final = 60


class NetworkSample(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern="^[a-f0-9]{24}$")
    src: str = Field(pattern="^[a-f0-9]{16}$")
    ts: float = Field(gt=0, allow_inf_nan=False)
    kind: Literal["probe", "active", "python"]
    hits: int = Field(ge=1, le=1000000)
    reason: str = Field(
        max_length=80,
        pattern="^(check_delivery|(no_device|device_header)([|](issued|repeat_error|unconfirmed))?"
        "|(secrets|diagnostics|cms|traversal)(,(secrets|diagnostics|cms|traversal)){0,3})$",
    )
    historical: Literal[0, 1]
    protected: Literal[0, 1]


class NetworkCount(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Literal[
        "probe", "active", "inactive", "unmatched_happ", "python", "other", "unknown_state"
    ]
    today: int = Field(ge=0, le=2147483647)
    yesterday: int = Field(ge=0, le=2147483647)


class NetworkSnapshot(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal[1]
    now: int = Field(gt=0)
    last_ok: int = Field(gt=0)
    snapshot: int = Field(gt=0)
    gaps: int = Field(ge=0)
    truncated: bool
    totals: list[NetworkCount] = Field(max_length=7)
    items: list[NetworkSample] = Field(max_length=1000)


class NetworkReport(BaseModel):
    state: Literal["disabled", "unavailable", "stale", "ready"]
    data: Optional[NetworkSnapshot]
    seen: list[str]


def read_snapshot(directory: Path, now: int) -> NetworkReport:
    try:
        if not directory.exists():
            return NetworkReport(state="disabled", data=None, seen=[])
        fd = os.open(directory / "network.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return NetworkReport(state="unavailable", data=None, seen=[])
            raw = stream.read(_MAX_SIZE + 1)
        if len(raw) > _MAX_SIZE:
            return NetworkReport(state="unavailable", data=None, seen=[])
        data = NetworkSnapshot.model_validate_json(raw)
        if (
            len({x.id for x in data.items}) != len(data.items)
            or len({x.kind for x in data.totals}) != len(data.totals)
            or max(data.now, data.last_ok, data.snapshot) > now + _MAX_FUTURE
            or max(data.last_ok, data.snapshot) > data.now + _MAX_FUTURE
            or any(x.ts > data.now + _MAX_FUTURE for x in data.items)
        ):
            return NetworkReport(state="unavailable", data=None, seen=[])
        stale = (
            data.gaps > 0 or now - min(data.now, data.last_ok) > 180 or now - data.snapshot > 1800
        )
        return NetworkReport(state="stale" if stale else "ready", data=data, seen=[])
    except (OSError, ValidationError):
        # Never log contents, validation payloads or filesystem errors from the producer.
        return NetworkReport(state="unavailable", data=None, seen=[])


class NetworkStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def report(self) -> NetworkReport:
        result = await asyncio.to_thread(read_snapshot, _DIRECTORY, int(time.time()))
        if result.data and result.data.items:
            keys = [_PREFIX + x.id for x in result.data.items]
            markers = await self._redis.mget(keys)
            result.seen = [
                x.id for x, marker in zip(result.data.items, markers, strict=True) if marker
            ]
        return result

    async def acknowledge(self, incident_id: str, reviewer: int) -> None:
        await self._redis.set(_PREFIX + incident_id, str(reviewer), ex=TTL_30D, nx=True)
