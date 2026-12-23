from datetime import datetime, timedelta, timezone
import time

import pytest
from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models import AuditLog, DispatchDecisionLog, DispatchOffer, Notification, Order
from app.services import auto_dispatch
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_auto_dispatch_offer_accept_reject_timeout_and_pause(client, db_setup):
    auto_dispatch.reset_pause_state()
    admin_h = await login_as(client, db_setup["emails"]["admin"])
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="ad-r1")
    r2_h = await login_as(client, db_setup["emails"]["rider2"], device_uid="ad-r2")

    # Enable ai_auto mode
    res = await client.post("/api/v1/dispatch/pause", headers=admin_h, json={"paused": False})
    assert res.status_code == 200
    assert res.json()["paused"] is False
    assert res.json()["auto_assign_enabled"] is True

    # Create a normal order eligible for both rider1 and rider2
    o1 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Hub A",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Drop A",
                "drop_lat": 12.9760,
                "drop_lng": 77.6000,
                "customer_contact": "+919800000001",
                "sla_minutes": 90,
            },
        )
    ).json()

    # 1. Tick issues offer #1
    t1 = await client.post("/api/v1/dispatch/tick", headers=disp_h)
    assert t1.status_code == 200
    assert t1.json()["skipped"] is False
    offers = (await client.get("/api/v1/dispatch/offers?status=pending", headers=disp_h)).json()
    assert len(offers) == 1
    first_offer = offers[0]
    first_rider = first_offer["rider_id"]
    first_h = r1_h if first_rider == db_setup["rider1_id"] else r2_h
    second_h = r2_h if first_rider == db_setup["rider1_id"] else r1_h

    # 2. First rider rejects -> immediately re-runs solver excluding first rider & offers to the second!
    rej = await client.post(
        f"/api/v1/dispatch/offers/{first_offer['id']}/reject",
        headers=first_h,
        json={"reason": "Vehicle puncture"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
    assert rej.json()["reoffer"]["outcome"] == "offered"
    second_offer_id = rej.json()["reoffer"]["offer_id"]
    assert rej.json()["reoffer"]["rider_id"] != first_rider

    # 3. Expire second offer by backdating expires_at -> tick expires it, no riders left -> alerts dispatcher!
    async with AsyncSessionLocal() as db:
        off2 = (await db.execute(select(DispatchOffer).where(DispatchOffer.id == second_offer_id))).scalar_one()
        off2.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        await db.commit()

    t2 = await client.post("/api/v1/dispatch/tick", headers=disp_h)
    assert t2.status_code == 200
    assert t2.json()["expired_count"] == 1

    sq = (await client.get("/api/v1/dispatch/suggest-queue", headers=disp_h)).json()
    assert any(item["order_id"] == o1["id"] for item in sq)

    async with AsyncSessionLocal() as db:
        notifs = (await db.execute(select(Notification).where(Notification.event_type == "dispatch.offer_exhausted"))).scalars().all()
        assert len(notifs) >= 1

    # 4. New order + accept flow
    o2 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer2"],
                "pickup_address": "Cold Hub",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Hospital",
                "drop_lat": 12.9740,
                "drop_lng": 77.5980,
                "customer_contact": "+919800000002",
                "temp_control": True,
                "fragile": True,
                "sla_minutes": 90,
            },
        )
    ).json()
    t3 = await client.post("/api/v1/dispatch/tick", headers=disp_h)
    assert t3.status_code == 200
    o2_offers = [o for o in (await client.get("/api/v1/dispatch/offers?status=pending", headers=disp_h)).json() if o["order_id"] == o2["id"]]
    assert len(o2_offers) == 1
    acc_h = r1_h if o2_offers[0]["rider_id"] == db_setup["rider1_id"] else r2_h
    acc = await client.post(f"/api/v1/dispatch/offers/{o2_offers[0]['id']}/accept", headers=acc_h)
    assert acc.status_code == 200
    assert acc.json()["status"] == "accepted"
    assert acc.json()["assigned_route"] is not None

    # 5. Pause Auto stops new automatic offers immediately (< 2 s)
    t_start = time.monotonic()
    p_res = await client.post("/api/v1/dispatch/pause", headers=admin_h, json={"paused": True})
    assert p_res.status_code == 200
    assert (time.monotonic() - t_start) < 2.0
    assert p_res.json()["paused"] is True

    o3 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Hub B",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Drop B",
                "drop_lat": 12.9750,
                "drop_lng": 77.5990,
                "customer_contact": "+919800000003",
                "sla_minutes": 90,
            },
        )
    ).json()
    t4 = await client.post("/api/v1/dispatch/tick", headers=disp_h)
    assert t4.status_code == 200
    o3_offers = [o for o in (await client.get("/api/v1/dispatch/offers", headers=disp_h)).json() if o["order_id"] == o3["id"]]
    assert o3_offers == []


@pytest.mark.asyncio
async def test_safety_gates_and_single_leader_lock(client, db_setup, monkeypatch):
    auto_dispatch.reset_pause_state()
    admin_h = await login_as(client, db_setup["emails"]["admin"])
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    await client.post("/api/v1/dispatch/pause", headers=admin_h, json={"paused": False})

    # 1. Tight deadline margin pushes order to Suggest queue
    tight = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "A",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Far Drop",
                "drop_lat": 13.0600,
                "drop_lng": 77.7000,
                "customer_contact": "+919800000010",
                "sla_minutes": 10,
            },
        )
    ).json()
    await client.post("/api/v1/dispatch/tick", headers=disp_h)
    sq = (await client.get("/api/v1/dispatch/suggest-queue", headers=disp_h)).json()
    tight_entry = next(x for x in sq if x["order_id"] == tight["id"])
    assert any("low_deadline_margin" in g for g in tight_entry["gates"])

    # 2. Model unavailable pushes order to Suggest queue
    async def _fake_no_ml(*args, **kwargs):
        return {
            "solver": "greedy-fallback-heuristic",
            "solver_used": "greedy-fallback-heuristic",
            "ml_loaded": False,
            "model_version": "heuristic",
            "suggestions": [
                {
                    "order_id": o2["id"],
                    "rider_id": db_setup["rider1_id"],
                    "vehicle_type": "refrigerated_van",
                    "confidence": 0.9,
                    "eta_minutes": 10,
                    "predicted_score": 80.0,
                }
            ],
            "unassigned": [],
        }

    o2 = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "A",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Near",
                "drop_lat": 12.9730,
                "drop_lng": 77.5960,
                "customer_contact": "+919800000011",
                "sla_minutes": 90,
            },
        )
    ).json()
    monkeypatch.setattr(auto_dispatch, "request_dispatch_suggestions", _fake_no_ml)
    await client.post("/api/v1/dispatch/tick", headers=disp_h)
    sq2 = (await client.get("/api/v1/dispatch/suggest-queue", headers=disp_h)).json()
    o2_entry = next(x for x in sq2 if x["order_id"] == o2["id"])
    assert "model_unavailable" in o2_entry["gates"]

    # 3. Single-leader lock skips concurrent tick
    await auto_dispatch._PROCESS_LOCK.acquire()
    try:
        async with AsyncSessionLocal() as db:
            skipped = await auto_dispatch.run_auto_dispatch_tick(db, org_id=db_setup["org_a"])
            assert skipped["skipped"] is True
            assert skipped["reason"] == "leader_lock_held"
    finally:
        auto_dispatch._PROCESS_LOCK.release()


@pytest.mark.asyncio
async def test_manual_override_admin_only_required_reason_logged_and_flagged(client, db_setup):
    admin_h = await login_as(client, db_setup["emails"]["admin"])
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])

    # Order requiring cold-chain (rider2 bike is ineligible)
    ord_data = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Cold Hub",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Clinic",
                "drop_lat": 12.9750,
                "drop_lng": 77.5990,
                "customer_contact": "+919800000020",
                "temp_control": True,
            },
        )
    ).json()

    # 1. Dispatcher cannot override (403)
    disp_ov = await client.post(
        f"/api/v1/orders/{ord_data['id']}/assign",
        headers=disp_h,
        json={"rider_id": db_setup["rider2_id"], "override": True, "override_reason": "Trying override"},
    )
    assert disp_ov.status_code == 403

    # 2. Admin without reason rejected (400)
    no_reason = await client.post(
        f"/api/v1/orders/{ord_data['id']}/assign",
        headers=admin_h,
        json={"rider_id": db_setup["rider2_id"], "override": True, "override_reason": "   "},
    )
    assert no_reason.status_code == 400

    # 3. Admin with valid reason succeeds, flags order, and writes decision + audit logs
    ok = await client.post(
        f"/api/v1/orders/{ord_data['id']}/assign",
        headers=admin_h,
        json={"rider_id": db_setup["rider2_id"], "override": True, "override_reason": "Emergency insulated box placed on bike"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["manual_override"] is True
    assert body["anomaly_flag"] is True
    assert body["override_reason"] == "Emergency insulated box placed on bike"

    async with AsyncSessionLocal() as db:
        dlog = (
            await db.execute(
                select(DispatchDecisionLog).where(
                    DispatchDecisionLog.order_id == ord_data["id"],
                    DispatchDecisionLog.mode == "manual_override",
                )
            )
        ).scalar_one_or_none()
        assert dlog is not None
        assert dlog.override_reason == "Emergency insulated box placed on bike"
        alog = (
            await db.execute(
                select(AuditLog).where(
                    AuditLog.resource_id == ord_data["id"],
                    AuditLog.action == "order.manual_override",
                )
            )
        ).scalar_one_or_none()
        assert alog is not None
