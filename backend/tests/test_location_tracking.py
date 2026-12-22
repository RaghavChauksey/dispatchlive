from datetime import datetime, timedelta, timezone
import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_location_batch_dedupe_geofence_and_tracking_cutoff(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-r1")
    c1_h = await login_as(client, db_setup["emails"]["customer1"])

    o = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Pickup",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Drop",
                "drop_lat": 12.9750,
                "drop_lng": 77.5990,
                "customer_contact": "+919900001111",
            },
        )
    ).json()
    oid, otp = o["id"], o["delivery_otp"]
    await client.post(f"/api/v1/orders/{oid}/assign", headers=disp_h, json={"rider_id": db_setup["rider1_id"]})
    await client.post(f"/api/v1/orders/{oid}/status", headers=r1_h, json={"to_status": "ACCEPTED"})

    now = datetime.now(timezone.utc)
    # Offline queue batch with duplicate seq=101 -> deduplicated
    batch = await client.post(
        "/api/v1/locations/batch",
        headers=r1_h,
        json={
            "pings": [
                {"seq": 100, "lat": 12.9715, "lng": 77.5945, "speed_mps": 4.0, "battery_pct": 85, "recorded_at": (now - timedelta(seconds=10)).isoformat()},
                {"seq": 101, "lat": 12.9716, "lng": 77.5946, "speed_mps": 0.5, "battery_pct": 84, "recorded_at": now.isoformat()},
                {"seq": 101, "lat": 12.9716, "lng": 77.5946, "speed_mps": 0.5, "battery_pct": 84, "recorded_at": now.isoformat()},
            ]
        },
    )
    assert batch.status_code == 201
    bdata = batch.json()
    assert bdata["inserted"] == 2
    assert bdata["duplicates"] == 1
    # Within 50m of pickup triggers geofence suggestion
    assert any(s["suggested_status"] == "ARRIVED_PICKUP" for s in bdata["geofence_suggestions"])

    # Customer sees live rider location during active delivery
    track_active = (await client.get(f"/api/v1/orders/{oid}/tracking", headers=c1_h)).json()
    assert track_active["tracking_active"] is True
    assert track_active["rider_location"] is not None

    # Deliver far from drop location -> flagged anomaly
    for st in ("ARRIVED_PICKUP", "PICKED_UP", "IN_TRANSIT", "ARRIVED_DROP"):
        await client.post(f"/api/v1/orders/{oid}/status", headers=r1_h, json={"to_status": st})
    deliv = await client.post(
        f"/api/v1/orders/{oid}/status",
        headers=r1_h,
        json={"to_status": "DELIVERED", "otp": otp, "lat": 12.9900, "lng": 77.6200},
    )
    assert deliv.status_code == 200
    assert deliv.json()["anomaly_flag"] is True

    # Customer tracking stops immediately after DELIVERED
    track_done = (await client.get(f"/api/v1/orders/{oid}/tracking", headers=c1_h)).json()
    assert track_done["tracking_active"] is False
    assert track_done["rider_location"] is None
