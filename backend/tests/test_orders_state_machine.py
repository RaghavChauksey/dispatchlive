import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_state_machine_and_pod_enforcement(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    r1_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-r1")

    # Create COD order
    create = await client.post(
        "/api/v1/orders",
        headers=disp_h,
        json={
            "customer_id": db_setup["users"]["customer1"],
            "pickup_address": "Hub 1",
            "pickup_lat": 12.9716,
            "pickup_lng": 77.5946,
            "drop_address": "Drop 1",
            "drop_lat": 12.9750,
            "drop_lng": 77.5990,
            "customer_contact": "+919900112233",
            "cod_amount": 500.0,
        },
    )
    assert create.status_code == 201
    order = create.json()
    oid = order["id"]
    otp = order["delivery_otp"]

    # Invalid jump CREATED -> DELIVERED returns 409
    bad = await client.post(f"/api/v1/orders/{oid}/status", headers=disp_h, json={"to_status": "DELIVERED"})
    assert bad.status_code == 409

    # Assign to rider 1
    assign = await client.post(f"/api/v1/orders/{oid}/assign", headers=disp_h, json={"rider_id": db_setup["rider1_id"]})
    assert assign.status_code == 200
    assert assign.json()["status"] == "ASSIGNED"

    # Progress validly to ARRIVED_DROP
    for st in ("ACCEPTED", "ARRIVED_PICKUP", "PICKED_UP", "IN_TRANSIT", "ARRIVED_DROP"):
        r = await client.post(f"/api/v1/orders/{oid}/status", headers=r1_h, json={"to_status": st, "lat": 12.9750, "lng": 77.5990})
        assert r.status_code == 200, f"failed transition to {st}: {r.text}"

    # DELIVERED without proof rejected with 409
    no_pod = await client.post(f"/api/v1/orders/{oid}/status", headers=r1_h, json={"to_status": "DELIVERED"})
    assert no_pod.status_code == 409

    # Pre-signed photo upload URL works
    up = await client.post(f"/api/v1/orders/{oid}/proof/upload-url", headers=r1_h, json={"filename": "pod.jpg"})
    assert up.status_code == 200
    assert "s3_key" in up.json()

    # Submit OTP proof WITHOUT cod_confirmed -> DELIVERED still blocked by COD rule
    pod_ok = await client.post(
        f"/api/v1/orders/{oid}/proof",
        headers=r1_h,
        json={"proof_type": "otp", "otp": otp, "cod_confirmed": False, "lat": 12.9750, "lng": 77.5990},
    )
    assert pod_ok.status_code == 201
    cod_missing = await client.post(f"/api/v1/orders/{oid}/status", headers=r1_h, json={"to_status": "DELIVERED"})
    assert cod_missing.status_code == 409

    # Deliver with cod_confirmed=True succeeds
    done = await client.post(
        f"/api/v1/orders/{oid}/status",
        headers=r1_h,
        json={"to_status": "DELIVERED", "cod_confirmed": True, "lat": 12.9750, "lng": 77.5990},
    )
    assert done.status_code == 200
    assert done.json()["status"] == "DELIVERED"

    # Terminal state rejects further transitions
    reopen = await client.post(f"/api/v1/orders/{oid}/status", headers=disp_h, json={"to_status": "IN_TRANSIT"})
    assert reopen.status_code == 409
