import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_rider_sos_reaches_admin_notifications_and_can_be_acknowledged(client, db_setup):
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-r1")
    admin_h = await login_as(client, db_setup["emails"]["admin"])

    sos = await client.post(
        "/api/v1/notifications/sos",
        headers=r1_h,
        json={"lat": 12.9742, "lng": 77.6195, "message": "Flat tire & unsafe road"},
    )
    assert sos.status_code == 201, sos.text
    sid = sos.json()["id"]
    assert sos.json()["event_type"] == "rider.sos"
    assert sos.json()["status"] == "unread"

    # Admin sees the rider SOS in GET /api/v1/notifications
    admin_list = (await client.get("/api/v1/notifications", headers=admin_h)).json()
    found = next((n for n in admin_list if n["id"] == sid), None)
    assert found is not None
    assert found["payload"]["message"] == "Flat tire & unsafe road"
    assert found["payload"]["lat"] == 12.9742

    # Admin acknowledges / marks read
    ack = await client.post(f"/api/v1/notifications/{sid}/read", headers=admin_h)
    assert ack.status_code == 200
    assert ack.json()["status"] == "read"
