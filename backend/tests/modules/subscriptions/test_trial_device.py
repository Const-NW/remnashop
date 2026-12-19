import asyncio
from hashlib import sha256
from uuid import uuid4

from redis.asyncio import Redis

from app.core.constants import REDIS_KEY_PREFIX, TTL_30D
from app.modules.subscriptions.usecases.publish_panel_event import observe_trial_device


async def test_trial_device_counts_distinct_accounts_once(redis: Redis) -> None:
    hwid = uuid4().hex
    key = f"{REDIS_KEY_PREFIX}trial_device:{sha256(hwid.encode()).hexdigest()}"
    try:
        assert await observe_trial_device(redis, "  ", 1, 10) == []
        assert await observe_trial_device(redis, hwid, 1, 10) == []
        assert 0 < await redis.ttl(key) <= TTL_30D
        await redis.expire(key, 60)
        results = await asyncio.gather(
            *(observe_trial_device(redis, hwid, user, user * 10) for user in (1, 2, 2, 3))
        )
        assert results[0] == []
        assert sorted(len(ids) for ids in results) == [0, 0, 1, 2]
        for user_id, matches in zip((1, 2, 2, 3), results, strict=True):
            assert user_id not in matches
            if matches:
                assert 1 in matches
        assert 0 < await redis.ttl(key) <= 60
        assert await observe_trial_device(redis, hwid, 4, 5) == []
        await redis.delete(key)
        assert await observe_trial_device(redis, hwid, 2, 20) == []
    finally:
        await redis.delete(key)
