"""Tests for Phase 5 polish: exact shift_started_at, Redis rate limiter, and Redis WS pub/sub fan-out."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_phase5.db")
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-dispatchlive-unit-tests-only-1234567890")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.models import Base, Organisation, Rider, User  # noqa: E402
from app.security import InMemoryRateLimiter  # noqa: E402
from app.services.auto_dispatch import compute_active_rider_loads  # noqa: E402
from app.services.redis_store import location_cache  # noqa: E402
from app.ws import ConnectionHub, WSClient  # noqa: E402


def test_exact_shift_started_at_hours_used() -> None:
    async def _run() -> None:
        mem_engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
        mem_session = async_sessionmaker(mem_engine, class_=AsyncSession, expire_on_commit=False)
        async with mem_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with mem_session() as db:
            org = Organisation(name="P5 Org", slug="p5-org-test")
            db.add(org)
            await db.flush()
            u = User(org_id=org.id, email="p5-rider@test.local", full_name="P5 Rider", password_hash="x")
            db.add(u)
            await db.flush()
            started = datetime.now(timezone.utc) - timedelta(hours=3, minutes=30)
            r = Rider(org_id=org.id, user_id=u.id, on_shift=True, status="available", shift_started_at=started)
            db.add(r)
            await db.commit()

            loads = await compute_active_rider_loads(db, org.id)
            assert r.id in loads
            assert 3.4 <= loads[r.id]["hours_used"] <= 3.6
            assert loads[r.id]["active_orders"] == 0

            # Going offline clears shift_started_at -> excluded from active shift hours
            row = (await db.execute(select(Rider).where(Rider.id == r.id))).scalar_one()
            row.on_shift = False
            row.shift_started_at = None
            await db.commit()
            loads_off = await compute_active_rider_loads(db, org.id)
            assert r.id not in loads_off

    asyncio.run(_run())


def test_rate_limiter_redis_and_fallback() -> None:
    async def _run() -> None:
        rl = InMemoryRateLimiter()
        # In-memory fallback
        assert await rl.allow_async("mem-key", limit=2, window_sec=60) is True
        assert await rl.allow_async("mem-key", limit=2, window_sec=60) is True
        assert await rl.allow_async("mem-key", limit=2, window_sec=60) is False

        # Fake Redis shared counter
        class FakeRedis:
            def __init__(self) -> None:
                self.counts: dict[str, int] = {}
                self.ttls: dict[str, int] = {}

            async def incr(self, key: str) -> int:
                self.counts[key] = self.counts.get(key, 0) + 1
                return self.counts[key]

            async def expire(self, key: str, ttl: int) -> None:
                self.ttls[key] = ttl

        fake = FakeRedis()
        orig = location_cache._redis
        location_cache._redis = fake
        try:
            assert await rl.allow_async("shared-key", limit=2, window_sec=60) is True
            assert await rl.allow_async("shared-key", limit=2, window_sec=60) is True
            assert await rl.allow_async("shared-key", limit=2, window_sec=60) is False
            assert len(fake.ttls) == 1
        finally:
            location_cache._redis = orig

    asyncio.run(_run())


def test_ws_hub_redis_remote_fanout_and_echo_skip() -> None:
    class FakeWS:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send_json(self, payload: dict) -> None:
            self.sent.append(payload)

    async def _run() -> None:
        hub = ConnectionHub()
        ws_admin = FakeWS()
        ws_other_org = FakeWS()
        hub._clients.append(WSClient(websocket=ws_admin, user_id="u1", org_id="org-a", role="admin"))  # type: ignore[arg-type]
        hub._clients.append(WSClient(websocket=ws_other_org, user_id="u2", org_id="org-b", role="admin"))  # type: ignore[arg-type]

        # Same-origin echo MUST be ignored
        echo = json.dumps({"origin": hub._instance_id, "kind": "admin_alert", "org_id": "org-a", "event": {"msg": "echo"}})
        await hub._handle_remote_message(echo)
        assert ws_admin.sent == []

        # Remote replica event delivered ONLY to org-a
        remote = json.dumps({"origin": "other-replica", "kind": "admin_alert", "org_id": "org-a", "event": {"msg": "hi"}})
        await hub._handle_remote_message(remote)
        assert len(ws_admin.sent) == 1
        assert ws_admin.sent[0] == {"type": "dispatch_alert", "data": {"msg": "hi"}}
        assert ws_other_org.sent == []

    asyncio.run(_run())
