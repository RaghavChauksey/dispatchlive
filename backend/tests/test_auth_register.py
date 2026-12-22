import pytest


@pytest.mark.asyncio
async def test_login_missing_user_redirects_and_register_saves_to_db(client, db_setup):
    # 1. Login with unknown email returns 404 USER_NOT_FOUND so UI navigates to Register page
    miss = await client.post("/api/v1/auth/login", json={"email": "newperson@example.com", "password": "Password@123!"})
    assert miss.status_code == 404
    assert miss.json()["detail"]["code"] == "USER_NOT_FOUND"

    # 2. Register as delivery rider -> saved to DB with Rider profile & audit log
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "newperson@example.com",
            "full_name": "New Rider",
            "phone": "+919845011199",
            "password": "Password@123!",
            "role": "rider",
            "device_uid": "mobile-001",
            "platform": "mobile-web",
        },
    )
    assert reg.status_code == 201, reg.text
    rdata = reg.json()
    assert rdata["user"]["role"] == "rider"
    assert rdata["user"]["rider_id"] is not None

    # 3. Duplicate register returns 409
    dup = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "newperson@example.com",
            "full_name": "New Rider",
            "password": "Password@123!",
            "role": "customer",
        },
    )
    assert dup.status_code == 409

    # 4. Wrong password for existing email returns 401 (NOT 404)
    wrong_pw = await client.post("/api/v1/auth/login", json={"email": "newperson@example.com", "password": "WrongPassword!"})
    assert wrong_pw.status_code == 401

    # 5. Correct login now succeeds and returns exact DB role
    ok = await client.post("/api/v1/auth/login", json={"email": "newperson@example.com", "password": "Password@123!", "device_uid": "mobile-001"})
    assert ok.status_code == 200
    assert ok.json()["user"]["role"] == "rider"

    # 6. Register customer and verify RBAC role
    cust_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "newcustomer@example.com",
            "full_name": "New Customer",
            "password": "Password@123!",
            "role": "customer",
        },
    )
    assert cust_reg.status_code == 201
    assert cust_reg.json()["user"]["role"] == "customer"
