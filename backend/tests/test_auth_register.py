import pytest
from app.config import Settings
from tests.conftest import login_as


def test_prod_refuses_default_or_short_secret_key():
    with pytest.raises(RuntimeError):
        Settings(app_env="prod", secret_key="dev-secret-key-change-in-production-32bytes").validate_production_secrets()
    with pytest.raises(RuntimeError):
        Settings(app_env="prod", secret_key="too-short-key").validate_production_secrets()
    # Strong 64-byte key passes
    Settings(app_env="prod", secret_key="x" * 64).validate_production_secrets()


@pytest.mark.asyncio
async def test_public_register_forces_customer_and_invite_rider_flows(client, db_setup):
    # 1. Login with unknown email returns 404 USER_NOT_FOUND
    miss = await client.post("/api/v1/auth/login", json={"email": "attacker@example.com", "password": "Password@123!"})
    assert miss.status_code == 404
    assert miss.json()["detail"]["code"] == "USER_NOT_FOUND"

    # 2. Register sending "role":"admin" MUST still create a customer!
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "attacker@example.com",
            "full_name": "Sneaky User",
            "password": "Password@123!",
            "role": "admin",
        },
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["user"]["role"] == "customer"
    cust_h = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    # Verify customer cannot hit admin endpoints
    assert (await client.get("/api/v1/audit", headers=cust_h)).status_code == 403

    # 3. Customer applies to become a rider -> admin approves -> becomes rider with Rider + Vehicle rows
    app_resp = await client.post(
        "/api/v1/riders/apply",
        headers=cust_h,
        json={"vehicle_type": "ev_scooter", "plate_number": "KA-01-APP-123", "capacity_kg": 30},
    )
    assert app_resp.status_code == 201
    app_id = app_resp.json()["id"]

    admin_h = await login_as(client, db_setup["emails"]["admin"])
    approve = await client.post(f"/api/v1/riders/applications/{app_id}/approve", headers=admin_h)
    assert approve.status_code == 200
    assert approve.json()["rider_id"] is not None

    # Re-login shows authoritative DB role is now rider
    relogin = await client.post("/api/v1/auth/login", json={"email": "attacker@example.com", "password": "Password@123!"})
    assert relogin.status_code == 200
    assert relogin.json()["user"]["role"] == "rider"

    # 4. Staff invite flow: admin creates invite, invitee signs up via /register-invite
    inv = await client.post(
        "/api/v1/auth/invites",
        headers=admin_h,
        json={"email": "newdisp@alpha.test", "role": "dispatcher", "expires_hours": 24},
    )
    assert inv.status_code == 201
    raw_token = inv.json()["invite_token"]

    inv_reg = await client.post(
        "/api/v1/auth/register-invite",
        json={"invite_token": raw_token, "full_name": "New Dispatcher", "password": "Password@123!"},
    )
    assert inv_reg.status_code == 201
    assert inv_reg.json()["user"]["role"] == "dispatcher"

    # Re-using invite token fails with 409
    reuse = await client.post(
        "/api/v1/auth/register-invite",
        json={"invite_token": raw_token, "full_name": "Reuse", "password": "Password@123!"},
    )
    assert reuse.status_code == 409
