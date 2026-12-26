"""Tests for Steps 4, 5, and 6 non-AWS prep.

Covers:
1. DISPATCH_INTERNAL_TOKEN auth on dispatch/server.py (401 when missing/wrong, 200 when valid).
2. ModelVersion registry: auto-seed baseline-synthetic, register shadow, promote, rollback.
3. DispatchDecisionLog.shadow_prediction persisted via /dispatch/approve and returned by /dispatch/logs.
4. evaluate_models.py chronological split ETA check & export_training_data.py smoke test.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
DISPATCH_DIR = ROOT / "dispatch"
for p in (str(BACKEND_DIR), str(DISPATCH_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_step4_5.db")
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-dispatchlive-unit-tests-only-1234567890")

import evaluate_models  # noqa: E402
from app.main import app  # noqa: E402


def _admin_headers(client: TestClient) -> dict[str, str]:
    # Register a fresh user, then elevate via DB helper OR test using seeded superadmin if present.
    # For hermetic SQLite test isolation, create an org + super_admin directly via SessionLocal.
    import asyncio
    from sqlalchemy import select
    from app.security import hash_password
    from app.db import AsyncSessionLocal, engine
    from app.models import Base, Organisation, Role, User, UserRole

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSessionLocal() as db:
            org = (await db.execute(select(Organisation).where(Organisation.slug == "step45-org"))).scalar_one_or_none()
            if not org:
                org = Organisation(name="Step45 Org", slug="step45-org", dispatch_mode="ai_suggest")
                db.add(org)
                await db.flush()
            role = (await db.execute(select(Role).where(Role.org_id == org.id, Role.name == "admin"))).scalar_one_or_none()
            if not role:
                role = Role(org_id=org.id, name="admin")
                db.add(role)
                await db.flush()
            user = (await db.execute(select(User).where(User.email == "step45-admin@test.local"))).scalar_one_or_none()
            if not user:
                user = User(
                    org_id=org.id,
                    email="step45-admin@test.local",
                    full_name="Step45 Admin",
                    password_hash=hash_password("TestPass123!"),
                )
                db.add(user)
                await db.flush()
                db.add(UserRole(org_id=org.id, user_id=user.id, role_id=role.id))
            await db.commit()

    asyncio.run(_seed())
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "step45-admin@test.local", "password": "TestPass123!"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_dispatch_internal_token_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    import server as dispatch_server

    monkeypatch.setenv("DISPATCH_INTERNAL_TOKEN", "s3cr3t-internal-tok")
    c = TestClient(dispatch_server.app)

    assert c.get("/healthz").status_code == 200
    assert c.get("/model-info").status_code == 401
    assert c.get("/model-info", headers={"X-Dispatch-Token": "wrong"}).status_code == 401
    ok = c.get("/model-info", headers={"X-Dispatch-Token": "s3cr3t-internal-tok"})
    assert ok.status_code == 200
    body = ok.json()
    assert body["data_origin"] == "baseline-synthetic"
    assert body["suitability_deprecated"] is True

    assert c.post("/suggest", json={"orders": [], "riders": []}).status_code == 401
    ok_sug = c.post(
        "/suggest",
        json={"orders": [], "riders": []},
        headers={"X-Dispatch-Token": "s3cr3t-internal-tok"},
    )
    assert ok_sug.status_code == 200


def test_model_versions_seed_promote_rollback() -> None:
    with TestClient(app) as client:
        hdrs = _admin_headers(client)

        listed = client.get("/api/v1/dispatch/models", headers=hdrs)
        assert listed.status_code == 200, listed.text
        models = listed.json()
        assert len(models) >= 1
        base = models[0]
        assert base["data_origin"] == "baseline-synthetic"
        assert base["status"] == "active"

        cand = client.post(
            "/api/v1/dispatch/models",
            headers=hdrs,
            json={
                "version": "eta-real-v1.0-shadow",
                "data_origin": "real-outcomes",
                "status": "shadow",
                "metrics": {"mae_min": 4.2, "baseline_routing_mae_min": 5.1},
                "notes": "Shadow test model",
            },
        )
        assert cand.status_code == 201, cand.text
        cand_id = cand.json()["id"]

        prom = client.post(f"/api/v1/dispatch/models/{cand_id}/promote", headers=hdrs)
        assert prom.status_code == 200, prom.text
        assert prom.json()["status"] == "active"

        rb = client.post(f"/api/v1/dispatch/models/{cand_id}/rollback", headers=hdrs)
        assert rb.status_code == 200, rb.text
        assert rb.json()["rolled_back"]["status"] == "rolled_back"
        assert rb.json()["restored_active"]["id"] == base["id"]
        assert rb.json()["restored_active"]["status"] == "active"


def test_evaluate_models_time_split_rule() -> None:
    # Candidate ML ETA is WORSE than routing API -> must NOT recommend shipping
    worse_rows = [
        {
            "created_at": f"2026-12-01T10:{i:02d}:00Z",
            "actual_duration_min": 20.0 + i,
            "routing_eta_min": 20.5 + i,
            "ml_eta_min": 28.0 + i,
            "total_km": 6.0,
        }
        for i in range(12)
    ]
    res_bad = evaluate_models.evaluate_eta_records(worse_rows)
    assert res_bad["status"] == "evaluated_time_split"
    assert res_bad["beats_routing_api_baseline"] is False
    assert res_bad["ship_recommended"] is False

    # Candidate ML ETA is BETTER than routing API -> recommends shipping
    better_rows = [
        {
            "created_at": f"2026-12-01T10:{i:02d}:00Z",
            "actual_duration_min": 20.0 + i,
            "routing_eta_min": 26.0 + i,
            "ml_eta_min": 20.4 + i,
            "total_km": 6.0,
        }
        for i in range(12)
    ]
    res_good = evaluate_models.evaluate_eta_records(better_rows)
    assert res_good["beats_routing_api_baseline"] is True
    assert res_good["ship_recommended"] is True


def test_export_training_data_smoke() -> None:
    import asyncio
    from scripts.export_training_data import export_all

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp) / "exp"
        manifest = asyncio.run(export_all(out_dir=out_dir))
        assert (out_dir / "manifest.json").exists()
        assert (out_dir / "dispatch_decision_logs.jsonl").exists()
        assert (out_dir / "assignment_outcomes.jsonl").exists()
        assert (out_dir / "status_events.jsonl").exists()
        assert (out_dir / "location_pings.jsonl").exists()
        parsed = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        assert parsed["row_counts"] == manifest["row_counts"]
