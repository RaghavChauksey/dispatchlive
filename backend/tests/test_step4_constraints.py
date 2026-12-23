import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_bulky_narrow_lane_cost_min_and_cod_deposit_reset(client, db_setup):
    admin_h = await login_as(client, db_setup["emails"]["admin"])
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-s4-r1")

    # Add a new EV scooter rider (low operating cost, 2-wheeler) and a Tempo rider (bulky class)
    ev_user = (
        await client.post(
            "/api/v1/users",
            headers=admin_h,
            json={"email": "ev@alpha.test", "full_name": "EV Rider", "password": "Password@123!", "role": "rider"},
        )
    ).json()
    tempo_user = (
        await client.post(
            "/api/v1/users",
            headers=admin_h,
            json={"email": "tempo@alpha.test", "full_name": "Tempo Rider", "password": "Password@123!", "role": "rider"},
        )
    ).json()

    # Create bulky vehicle + assign manually via direct DB update for clean test setup
    from sqlalchemy import select
    from app.db import AsyncSessionLocal
    from app.models import Rider, Vehicle

    async with AsyncSessionLocal() as db:
        v_ev = Vehicle(org_id=db_setup["org_a"], plate_number="KA-EV-1", vehicle_type="ev_scooter", capacity_kg=30, capacity_vol=0.5, cold_chain=False)
        v_tempo = Vehicle(org_id=db_setup["org_a"], plate_number="KA-TP-1", vehicle_type="tempo", capacity_kg=450, capacity_vol=3.0, cold_chain=False)
        db.add_all([v_ev, v_tempo])
        await db.flush()
        r_ev = (await db.execute(select(Rider).where(Rider.user_id == ev_user["id"]))).scalar_one()
        r_tempo = (await db.execute(select(Rider).where(Rider.user_id == tempo_user["id"]))).scalar_one()
        r_ev.vehicle_id, r_ev.on_shift, r_ev.status, r_ev.trust_score, r_ev.last_lat, r_ev.last_lng = v_ev.id, True, "available", 0.9, 12.9716, 77.5946
        r_tempo.vehicle_id, r_tempo.on_shift, r_tempo.status, r_tempo.trust_score, r_tempo.last_lat, r_tempo.last_lng = v_tempo.id, True, "available", 0.9, 12.9716, 77.5946
        ev_rid, tempo_rid = r_ev.id, r_tempo.id
        await db.commit()

    # 1. Bulky order: manual assign to EV scooter MUST be rejected with 409 (shared eligibility!)
    bulky = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "IKEA",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Home",
                "drop_lat": 12.9750,
                "drop_lng": 77.5990,
                "customer_contact": "+919845011111",
                "is_bulky": True,
                "weight_kg": 25,
            },
        )
    ).json()
    bad_man = await client.post(f"/api/v1/orders/{bulky['id']}/assign", headers=disp_h, json={"rider_id": ev_rid})
    assert bad_man.status_code == 409
    assert "Bulky" in bad_man.json()["detail"]

    # AI auto-assign picks Tempo (or refrigerated_van) — never EV scooter
    auto_b = await client.post("/api/v1/dispatch/auto-assign", headers=disp_h, json={"order_ids": [bulky["id"]]})
    assert auto_b.status_code == 200
    assert auto_b.json()["assigned"][0]["vehicle_type"] in ("tempo", "refrigerated_van", "tata_ace", "mini_truck", "van")

    # 2. Narrow-lane order: manual assign to Tempo MUST be rejected with 409
    narrow = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Market",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Old Lane",
                "drop_lat": 12.9740,
                "drop_lng": 77.5970,
                "customer_contact": "+919845022222",
                "narrow_lane": True,
                "weight_kg": 2.0,
            },
        )
    ).json()
    bad_nl = await client.post(f"/api/v1/orders/{narrow['id']}/assign", headers=disp_h, json={"rider_id": tempo_rid})
    assert bad_nl.status_code == 409
    assert "Narrow lane" in bad_nl.json()["detail"]

    # AI suggest chooses low-cost EV scooter (cost minimization!) over larger vehicles
    sugg_nl = (await client.post("/api/v1/dispatch/suggest", headers=disp_h, json={"order_ids": [narrow["id"]]})).json()
    assert sugg_nl["suggestions"][0]["vehicle_type"] in ("ev_scooter", "bike", "motorbike", "bicycle", "cargo_bike")

    # 3. COD cap block -> rider submits deposit -> admin approves -> current_cod resets
    async with AsyncSessionLocal() as db:
        r1 = (await db.execute(select(Rider).where(Rider.id == db_setup["rider1_id"]))).scalar_one()
        r1.current_cod = 4900.0  # cod_cap is 5000
        await db.commit()

    cod_ord = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Store",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Flat",
                "drop_lat": 12.9740,
                "drop_lng": 77.5970,
                "customer_contact": "+919845033333",
                "cod_amount": 500.0,
            },
        )
    ).json()
    blocked_cod = await client.post(f"/api/v1/orders/{cod_ord['id']}/assign", headers=disp_h, json={"rider_id": db_setup["rider1_id"]})
    assert blocked_cod.status_code == 409
    assert "COD cap" in blocked_cod.json()["detail"]

    dep = await client.post(
        f"/api/v1/riders/{db_setup['rider1_id']}/cod/deposit",
        headers=r1_h,
        json={"amount": 4900.0, "reference_note": "UPI ref #991"},
    )
    assert dep.status_code == 201
    approve = await client.post(f"/api/v1/riders/cod/deposits/{dep.json()['id']}/approve", headers=admin_h)
    assert approve.status_code == 200
    assert approve.json()["new_current_cod"] == 0.0

    # Now manual assign of the COD order succeeds!
    ok_cod = await client.post(f"/api/v1/orders/{cod_ord['id']}/assign", headers=disp_h, json={"rider_id": db_setup["rider1_id"]})
    assert ok_cod.status_code == 200
