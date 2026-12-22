from datetime import datetime, timezone
import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_routing_fallback_and_gps_traffic_hotspots(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-r1-rt")

    # Send slow GPS pings to create a measurable congested hotspot cell
    now = datetime.now(timezone.utc)
    await client.post(
        "/api/v1/locations/batch",
        headers=r1_h,
        json={
            "pings": [
                {"seq": 5001, "lat": 12.971, "lng": 77.594, "speed_mps": 2.0, "battery_pct": 88, "recorded_at": now.isoformat()},
                {"seq": 5002, "lat": 12.972, "lng": 77.595, "speed_mps": 2.2, "battery_pct": 87, "recorded_at": now.isoformat()},
            ]
        },
    )

    # Traffic hotspots computes congestion ratio from real rider GPS pings
    hs = await client.get("/api/v1/routing/traffic-hotspots", headers=disp_h)
    assert hs.status_code == 200, hs.text
    hdata = hs.json()
    assert hdata["source"] == "rider-gps-derived"
    assert len(hdata["hotspots"]) >= 1
    assert hdata["hotspots"][0]["level"] == "severe"
    assert hdata["hotspots"][0]["traffic_ratio"] >= 2.0

    # Routes endpoint returns at least 1 valid route (OSRM or deterministic fallback when offline)
    rt = await client.post(
        "/api/v1/routing/routes",
        headers=disp_h,
        json={"pickup_lat": 12.9716, "pickup_lng": 77.5946, "drop_lat": 12.9784, "drop_lng": 77.6408},
    )
    assert rt.status_code == 200
    rdata = rt.json()
    assert len(rdata["routes"]) >= 1
    assert len(rdata["routes"][0]["polyline"]) >= 2
    assert "traffic_label" in rdata
