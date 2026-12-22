"""Redis latest-position cache & pub/sub with clean in-memory fallback for local dev/tests."""
import json
from typing import Any

from app.config import get_settings

try:
    import redis.asyncio as aioredis  # type: ignore
except Exception:
    aioredis = None


class LocationCache:
    def __init__(self) -> None:
        self._memory: dict[str, dict[str, dict[str, Any]]] = {}  # org_id -> rider_id -> payload
        self._redis = None

    async def connect(self) -> None:
        settings = get_settings()
        if settings.redis_enabled and aioredis is not None:
            try:
                client = aioredis.from_url(settings.redis_url, decode_responses=True)
                await client.ping()
                self._redis = client
            except Exception:
                self._redis = None

    async def ping(self) -> bool:
        if self._redis is None:
            return True  # In-memory mode ready
        try:
            await self._redis.ping()
            return True
        except Exception:
            return False

    async def set_rider_position(self, org_id: str, rider_id: str, data: dict[str, Any]) -> None:
        self._memory.setdefault(org_id, {})[rider_id] = data
        if self._redis is not None:
            try:
                await self._redis.hset(f"org:{org_id}:rider_pos", rider_id, json.dumps(data))
                await self._redis.publish(f"org:{org_id}:locations", json.dumps(data))
            except Exception:
                pass

    async def get_org_positions(self, org_id: str) -> dict[str, dict[str, Any]]:
        if self._redis is not None:
            try:
                raw = await self._redis.hgetall(f"org:{org_id}:rider_pos")
                if raw:
                    return {k: json.loads(v) for k, v in raw.items()}
            except Exception:
                pass
        return dict(self._memory.get(org_id, {}))

    async def get_rider_position(self, org_id: str, rider_id: str) -> dict[str, Any] | None:
        if self._redis is not None:
            try:
                val = await self._redis.hget(f"org:{org_id}:rider_pos", rider_id)
                if val:
                    return json.loads(val)
            except Exception:
                pass
        return self._memory.get(org_id, {}).get(rider_id)

    def reset_memory(self) -> None:
        self._memory.clear()


location_cache = LocationCache()
