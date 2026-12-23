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


@pytest.mark.asyncio
async def test_allotment_automatically_plots_fastest_path(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-r1-auto-rt")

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
                "drop_lat": 12.9784,
                "drop_lng": 77.6408,
                "customer_contact": "+919000001234",
            },
        )
    ).json()
    assert o1["assigned_route"] is None

    # 1. Manual allotment auto-plots fastest route (Rider -> Pickup -> Drop)
    assigned = await client.post(
        f"/api/v1/orders/{o1['id']}/assign",
        headers=disp_h,
        json={"rider_id": db_setup["rider1_id"], "reason": "Manual route test"},
    )
    assert assigned.status_code == 200
    rt = assigned.json()["assigned_route"]
    assert rt is not None
    assert rt["label"] == "Fastest"
    assert rt["includes_rider_approach"] is True
    assert len(rt["polyline"]) >= 2

    # 2. Rider reads order and immediately sees the plotted fastest path
    rider_orders = (await client.get("/api/v1/orders", headers=r1_h)).json()
    mine = next(o for o in rider_orders if o["id"] == o1["id"])
    assert mine["assigned_route"]["route_id"] == rt["route_id"]
    assert len(mine["assigned_route"]["polyline"]) >= 2

    # 3. AI auto-assign also auto-plots fastest route on a new order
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
                "drop_lat": 12.9760,
                "drop_lng": 77.6010,
                "customer_contact": "+919000005678",
                "temp_control": True,
                "fragile": True,
            },
        )
    ).json()
    auto = await client.post("/api/v1/dispatch/auto-assign", headers=disp_h, json={"order_ids": [o2["id"]]})
    assert auto.status_code == 200
    assert auto.json()["assigned_count"] == 1
    assert auto.json()["matrix_source"] is not None
    assert auto.json()["assigned"][0]["assigned_route"]["label"] == "Fastest"
    assert len(auto.json()["assigned"][0]["assigned_route"]["polyline"]) >= 2


@pytest.mark.asyncio
async def test_road_matrix_cache_rounds_coordinates(monkeypatch):
    from app.services import routing_service

    routing_service.clear_matrix_cache()
    calls = {"count": 0}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "code": "Ok",
                "distances": [[0.0, 2400.0], [2400.0, 0.0]],
                "durations": [[0.0, 360.0], [360.0, 0.0]],
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            calls["count"] += 1
            return _FakeResp()

    monkeypatch.setattr(routing_service.httpx, "AsyncClient", _FakeClient)

    # First call hits OSRM table API once
    m1 = await routing_service.compute_road_matrix([(12.97161, 77.59461), (12.98001, 77.61001)])
    assert m1["source"] == "osrm-table"
    assert m1["cache_hit"] is False
    assert m1["distances_km"][0][1] == 2.4
    assert m1["durations_min"][0][1] == 6.0
    assert calls["count"] == 1

    # Second call with tiny GPS jitter inside the same 0.001 deg (~110 m) cell hits cache (0 extra HTTP calls!)
    m2 = await routing_service.compute_road_matrix([(12.97189, 77.59489), (12.98029, 77.61029)])
    assert m2["source"] == "osrm-table"
    assert m2["cache_hit"] is True
    assert calls["count"] == 1
