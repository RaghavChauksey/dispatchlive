import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import AsyncSessionLocal
from tests.conftest import login_as


@pytest.mark.asyncio
async def test_audit_log_records_mutations_and_is_immutable(client, db_setup):
    disp_h = await login_as(client, db_setup["emails"]["dispatcher"])
    aud_h = await login_as(client, db_setup["emails"]["auditor"])
    sa_h = await login_as(client, db_setup["emails"]["super_admin"])

    await client.post(
        "/api/v1/orders",
        headers=disp_h,
        json={
            "customer_id": db_setup["users"]["customer1"],
            "pickup_address": "A",
            "pickup_lat": 12.97,
            "pickup_lng": 77.59,
            "drop_address": "B",
            "drop_lat": 12.98,
            "drop_lng": 77.60,
            "customer_contact": "+919111111111",
        },
    )

    logs = (await client.get("/api/v1/audit", headers=aud_h)).json()
    actions = {l["action"] for l in logs}
    assert "auth.login" in actions
    assert "order.create" in actions

    audit_id = logs[0]["id"]
    # API blocks modification & deletion even for super_admin
    assert (await client.patch(f"/api/v1/audit/{audit_id}", headers=sa_h)).status_code == 403
    assert (await client.delete(f"/api/v1/audit/{audit_id}", headers=sa_h)).status_code == 403

    # DB trigger blocks raw UPDATE and DELETE
    async with AsyncSessionLocal() as db:
        with pytest.raises(IntegrityError):
            await db.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE id = :id"), {"id": audit_id})
            await db.commit()
        await db.rollback()
        with pytest.raises(IntegrityError):
            await db.execute(text("DELETE FROM audit_logs WHERE id = :id"), {"id": audit_id})
            await db.commit()
        await db.rollback()
