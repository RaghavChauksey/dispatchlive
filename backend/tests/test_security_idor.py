import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_rider_and_customer_idor_and_cross_tenant_isolation(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="r1-dev-a")
    r2_h = await login_as(client, db_setup["emails"]["rider2"], device_uid="r2-dev-a")
    c1_h = await login_as(client, db_setup["emails"]["customer1"])
    c2_h = await login_as(client, db_setup["emails"]["customer2"])
    org_b_h = await login_as(client, db_setup["emails"]["admin_b"])

    # Create order for customer1 and assign to rider1
    o = (
        await client.post(
            "/api/v1/orders",
            headers=disp_h,
            json={
                "customer_id": db_setup["users"]["customer1"],
                "pickup_address": "Secret Pickup",
                "pickup_lat": 12.97,
                "pickup_lng": 77.59,
                "drop_address": "Secret Drop",
                "drop_lat": 12.98,
                "drop_lng": 77.60,
                "customer_contact": "+919876543210",
            },
        )
    ).json()
    oid = o["id"]
    await client.post(f"/api/v1/orders/{oid}/assign", headers=disp_h, json={"rider_id": db_setup["rider1_id"]})

    # Rider2 cannot read Rider1's order or location history
    assert (await client.get(f"/api/v1/orders/{oid}", headers=r2_h)).status_code == 403
    assert (await client.get(f"/api/v1/locations/riders/{db_setup['rider1_id']}/history", headers=r2_h)).status_code == 403

    # Customer2 cannot read Customer1's order or tracking (IDOR)
    assert (await client.get(f"/api/v1/orders/{oid}", headers=c2_h)).status_code == 403
    assert (await client.get(f"/api/v1/orders/{oid}/tracking", headers=c2_h)).status_code == 403
    assert (await client.get(f"/api/v1/orders/{oid}", headers=c1_h)).status_code == 200

    # Cross-tenant Org B admin cannot access Org A order
    assert (await client.get(f"/api/v1/orders/{oid}", headers=org_b_h)).status_code == 403

    # Privilege escalation blocked: rider cannot change own role
    assert (await client.patch(f"/api/v1/users/{db_setup['users']['rider1']}/role", headers=r1_h, json={"role": "admin"})).status_code == 403

    # Device binding: rider1 logs in from a second device -> first device token rejected
    r1_new = await login_as(client, db_setup["emails"]["rider1"], device_uid="r1-dev-b")
    assert (await client.get("/api/v1/auth/me", headers=r1_h)).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers=r1_new)).status_code == 200
