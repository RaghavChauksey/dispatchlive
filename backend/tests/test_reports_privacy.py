import pytest
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_reports_csv_and_privacy_endpoints(client, db_setup):
    admin_h = await login_as(client, db_setup["emails"]["admin"])
    c2_h = await login_as(client, db_setup["emails"]["customer2"])

    summary = await client.get("/api/v1/reports/summary", headers=admin_h)
    assert summary.status_code == 200
    assert "cod_reconciliation" in summary.json()

    csv_resp = await client.get("/api/v1/reports/export.csv", headers=admin_h)
    assert csv_resp.status_code == 200
    assert "rider_id,rider_name,deliveries" in csv_resp.text

    # Customer PII export & delete
    export = await client.get("/api/v1/privacy/export", headers=c2_h)
    assert export.status_code == 200
    assert export.json()["user"]["email"] == db_setup["emails"]["customer2"]

    delete = await client.delete("/api/v1/privacy/me", headers=c2_h)
    assert delete.status_code == 200
    assert delete.json()["status"] == "anonymized"
    # Deleted user token is immediately revoked
    assert (await client.get("/api/v1/auth/me", headers=c2_h)).status_code == 401

    # Retention purge endpoint works for admin
    purge = await client.post("/api/v1/privacy/retention/purge", headers=admin_h)
    assert purge.status_code == 200
    assert "deleted_pings" in purge.json()
