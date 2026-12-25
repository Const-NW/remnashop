from typing import Final, Optional
from uuid import uuid4

from redis.asyncio import Redis

from app.core.constants import REDIS_KEY_PREFIX, TTL_1D, TTL_1H
from app.modules.antifraud.dto import AntifraudScanResultDto, AntifraudScanStatusDto

_RUNNING_KEY: Final[str] = f"{REDIS_KEY_PREFIX}antifraud:scan:running"
_RESULT_KEY: Final[str] = f"{REDIS_KEY_PREFIX}antifraud:scan:result"

# A redelivered job may refresh or finish only its own claim.
_RENEW: Final[str] = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('EXPIRE', KEYS[1], ARGV[2])
"""
_FINISH: Final[str] = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
return redis.call('DEL', KEYS[1])
"""


class AntifraudScanStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def claim(self) -> Optional[str]:
        scan_id = uuid4().hex
        if await self._redis.set(_RUNNING_KEY, scan_id, ex=TTL_1H, nx=True):
            return scan_id
        return None

    async def is_running(self) -> bool:
        return bool(await self._redis.exists(_RUNNING_KEY))

    async def renew(self, scan_id: str) -> bool:
        renewed = await self._redis.eval(  # type: ignore[misc]
            _RENEW, 1, _RUNNING_KEY, scan_id, TTL_1H
        )
        return bool(renewed)

    async def finish(self, result: AntifraudScanResultDto) -> None:
        await self._redis.eval(  # type: ignore[misc]
            _FINISH, 2, _RUNNING_KEY, _RESULT_KEY, result.id, result.model_dump_json(), TTL_1D
        )

    async def read(self) -> AntifraudScanStatusDto:
        running_id, raw_result = await self._redis.mget([_RUNNING_KEY, _RESULT_KEY])
        return AntifraudScanStatusDto(
            running_id=running_id,
            last=AntifraudScanResultDto.model_validate_json(raw_result) if raw_result else None,
        )
