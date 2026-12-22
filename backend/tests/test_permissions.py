import pytest
from app.rbac import PERMISSION_MATRIX, ROLES, has_permission
from tests.conftest import login_as


def test_deny_by_default_unknown_permission():
    for role in ROLES:
        assert has_permission(role, "unknown:action") is False


def test_permission_matrix_integrity():
    assert has_permission("super_admin", "orgs:manage")
    assert not has_permission("admin", "orgs:manage")
    assert has_permission("admin", "reports:export")
    assert has_permission("auditor", "reports:export")
    assert not has_permission("dispatcher", "reports:export")
    assert not has_permission("rider", "audit:read")
    assert not has_permission("customer", "location:read_org")
    assert set(PERMISSION_MATRIX["location:ingest"]) == {"rider"}


@pytest.mark.asyncio
async def test_api_rbac_enforcement(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    rider_h = await login_as(client, db_setup["emails"]["rider1"])
    aud_h = await login_as(client, db_setup["emails"]["auditor"])
    admin_h = await login_as(client, db_setup["emails"]["admin"])

    # Dispatcher cannot read audit logs or export CSV
    assert (await client.get("/api/v1/audit", headers=disp_h)).status_code == 403
    assert (await client.get("/api/v1/reports/export.csv", headers=disp_h)).status_code == 403

    # Auditor can read audit logs and export CSV, but cannot create orders
    assert (await client.get("/api/v1/audit", headers=aud_h)).status_code == 200
    assert (await client.get("/api/v1/reports/export.csv", headers=aud_h)).status_code == 200
    assert (
        await client.post(
            "/api/v1/orders",
            headers=aud_h,
            json={"pickup_address": "A", "pickup_lat": 12.9, "pickup_lng": 77.5, "drop_address": "B", "drop_lat": 12.95, "drop_lng": 77.55, "customer_contact": "+919999999999"},
        )
    ).status_code == 403

    # Rider cannot manage orgs or read org users
    assert (await client.get("/api/v1/orgs", headers=rider_h)).status_code == 403
    assert (await client.get("/api/v1/users", headers=rider_h)).status_code == 403

    # Admin cannot create global orgs (super_admin only)
    assert (await client.post("/api/v1/orgs", headers=admin_h, json={"name": "X", "slug": "x"})).status_code == 403
