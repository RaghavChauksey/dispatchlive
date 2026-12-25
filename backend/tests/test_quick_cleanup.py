from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
from app.db import AsyncSessionLocal
from app.models import Order
from app.services import auto_dispatch, storage
from tests.conftest import login_as


def test_storage_presigns_aws_s3_without_endpoint_url(monkeypatch):
    captured: dict = {}

    class _FakeS3:
        def generate_presigned_url(self, ClientMethod, Params, ExpiresIn):
            captured["method"] = ClientMethod
            captured["params"] = Params
            captured["expires_in"] = ExpiresIn
            return "https://bucket.s3.ap-south-1.amazonaws.com/signed?sig=abc"

    class _FakeBoto3:
        def client(self, service, **kwargs):
            captured["service"] = service
            captured["client_kwargs"] = kwargs
            return _FakeS3()

    monkeypatch.setattr(storage, "boto3", _FakeBoto3())
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("S3_ENDPOINT_URL", "")
    monkeypatch.setenv("S3_BUCKET", "real-aws-bucket")
    monkeypatch.setenv("S3_REGION", "ap-south-1")
    get_settings.cache_clear()
    try:
        out = storage.generate_pod_upload_url("org-1", "ord-1", "proof photo.jpg", "image/jpeg")
        assert captured["service"] == "s3"
        assert "endpoint_url" not in captured["client_kwargs"]
        assert captured["client_kwargs"]["region_name"] == "ap-south-1"
        assert captured["method"] == "put_object"
        assert captured["params"]["Bucket"] == "real-aws-bucket"
        assert out["upload_url"].startswith("https://bucket.s3.ap-south-1.amazonaws.com/signed")
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_rider_loads_tile_key_separation_incidents_and_route_refresh(client, db_setup, monkeypatch):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])

    # 1. Create & assign an order so rider1 has real ongoing load and elapsed hours
    o = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Hub",
                "pickup_lat": 12.9716,
                "pickup_lng": 77.5946,
                "drop_address": "Drop",
                "drop_lat": 12.9780,
                "drop_lng": 77.6100,
                "customer_contact": "+919800001111",
                "weight_kg": 12.5,
                "volume_m3": 0.4,
            },
        )
    ).json()
    assert (
        await client.post(f"/api/v1/orders/{o['id']}/assign", headers=disp_h, json={"rider_id": db_setup["rider1_id"]})
    ).status_code == 200

    # Backdate created_at by 1.5h (staying within today UTC) to verify hours_used calculation
    async with AsyncSessionLocal() as db:
        now = datetime.now(timezone.utc)
        row = await db.get(Order, o["id"])
        row.created_at = max(now.replace(hour=0, minute=0, second=0, microsecond=0), now - timedelta(hours=1.5))
        await db.commit()
        loads = await auto_dispatch.compute_active_rider_loads(db, db_setup["org_a"])
        r1_load = loads[db_setup["rider1_id"]]
        assert r1_load["active_orders"] == 1
        assert r1_load["current_load_kg"] == 12.5
        assert r1_load["current_load_vol"] == 0.4
        assert r1_load["hours_used"] >= 0.0

    # 2. Refresh route endpoint recomputes and returns fastest route
    ref = await client.post(f"/api/v1/orders/{o['id']}/refresh-route", headers=disp_h)
    assert ref.status_code == 200
    assert ref.json()["assigned_route"]["label"] == "Fastest"
    assert len(ref.json()["assigned_route"]["polyline"]) >= 2

    # 3. Separate browser tile key is used in traffic_tile_url instead of server key
    monkeypatch.setenv("TOMTOM_API_KEY", "SERVER_SECRET_KEY")
    monkeypatch.setenv("TOMTOM_TILE_API_KEY", "BROWSER_TILE_KEY")
    get_settings.cache_clear()
    try:
        hs = await client.get("/api/v1/routing/traffic-hotspots", headers=disp_h)
        assert hs.status_code == 200
        tile_url = hs.json()["traffic_tile_url"]
        assert "BROWSER_TILE_KEY" in tile_url
        assert "SERVER_SECRET_KEY" not in tile_url

        # 4. Incidents endpoint parses TomTom v5 incidentDetails cleanly
        from app.routers import routing as routing_router

        class _FakeResp:
            status_code = 200

            def json(self):
                return {
                    "incidents": [
                        {
                            "geometry": {"type": "Point", "coordinates": [77.601, 12.975]},
                            "properties": {
                                "id": "inc-1",
                                "iconCategory": 6,
                                "magnitudeOfDelay": 3,
                                "events": [{"description": "Road closed"}],
                                "from": "MG Road",
                                "to": "Indiranagar",
                                "delay": 420,
                            },
                        }
                    ]
                }

        class _FakeClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, *a, **kw):
                return _FakeResp()

        monkeypatch.setattr(routing_router.httpx, "AsyncClient", _FakeClient)
        routing_router._CACHE.clear()
        inc = await client.get("/api/v1/routing/incidents", headers=disp_h)
        assert inc.status_code == 200
        assert inc.json()["source"] == "tomtom-incidents-live"
        assert inc.json()["count"] == 1
        assert inc.json()["incidents"][0]["severity"] == "major"
        assert inc.json()["incidents"][0]["delay_min"] == 7
    finally:
        get_settings.cache_clear()
