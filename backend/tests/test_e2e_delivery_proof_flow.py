"""End-to-end delivery proof flow test:
Customer registers -> places order -> admin assigns -> rider delivers with OTP + photo -> customer sees DELIVERED.
"""
import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_e2e_customer_order_assign_rider_otp_photo_delivered(client, db_setup):
    # 1. Customer registers (attempts role escalation -> forced to customer)
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "e2ecust@alpha.test",
            "full_name": "E2E Customer",
            "phone": "+919845099988",
            "password": "Password@123!",
            "role": "super_admin",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["user"]["role"] == "customer"
    cust_h = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    # 2. Customer creates an order
    created = await client.post(
        "/api/v1/orders",
        headers=cust_h,
        json={
            "pickup_address": "MG Road Hub",
            "pickup_lat": 12.9716,
            "pickup_lng": 77.5946,
            "drop_address": "Indiranagar 12th Main",
            "drop_lat": 12.9784,
            "drop_lng": 77.6408,
            "customer_contact": "+919845099988",
            "weight_kg": 2.0,
            "cod_amount": 0.0,
        },
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]
    otp = created.json()["delivery_otp"]

    # 3. Admin assigns order to rider1
    admin_h = await login_as(client, db_setup["emails"]["admin"])
    assigned = await client.post(f"/api/v1/orders/{order_id}/assign", headers=admin_h, json={"rider_id": db_setup["rider1_id"]})
    assert assigned.status_code == 200
    assert assigned.json()["status"] == "ASSIGNED"

    # 4. Rider accepts & moves to ARRIVED_DROP
    rider_h = await login_as(client, db_setup["emails"]["rider1"], device_uid="dev-e2e-r1")
    for st in ("ACCEPTED", "ARRIVED_PICKUP", "PICKED_UP", "IN_TRANSIT", "ARRIVED_DROP"):
        resp = await client.post(
            f"/api/v1/orders/{order_id}/status",
            headers=rider_h,
            json={"to_status": st, "lat": 12.9784, "lng": 77.6408},
        )
        assert resp.status_code == 200, f"Transition to {st} failed: {resp.text}"

    # 5. Rider requests pre-signed photo upload URL and submits both photo + OTP proofs
    upload = await client.post(f"/api/v1/orders/{order_id}/proof/upload-url", headers=rider_h, json={"filename": "dropoff.jpg"})
    assert upload.status_code == 200
    s3_key = upload.json()["s3_key"]

    photo_pod = await client.post(
        f"/api/v1/orders/{order_id}/proof",
        headers=rider_h,
        json={"proof_type": "photo", "s3_key": s3_key, "lat": 12.9784, "lng": 77.6408},
    )
    assert photo_pod.status_code == 201

    otp_pod = await client.post(
        f"/api/v1/orders/{order_id}/proof",
        headers=rider_h,
        json={"proof_type": "otp", "otp": otp, "lat": 12.9784, "lng": 77.6408},
    )
    assert otp_pod.status_code == 201

    # 6. Rider marks DELIVERED
    delivered = await client.post(
        f"/api/v1/orders/{order_id}/status",
        headers=rider_h,
        json={"to_status": "DELIVERED", "lat": 12.9784, "lng": 77.6408},
    )
    assert delivered.status_code == 200
    assert delivered.json()["status"] == "DELIVERED"

    # 7. Customer sees DELIVERED and tracking stops immediately
    cust_view = await client.get(f"/api/v1/orders/{order_id}", headers=cust_h)
    assert cust_view.status_code == 200
    assert cust_view.json()["status"] == "DELIVERED"

    tracking = await client.get(f"/api/v1/orders/{order_id}/tracking", headers=cust_h)
    assert tracking.status_code == 200
    assert tracking.json()["tracking_active"] is False
    assert tracking.json()["rider_location"] is None
