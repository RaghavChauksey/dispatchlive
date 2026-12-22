from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.db import get_db
from app.models import LocationPing, Order, Organisation, User
from app.rbac import require_permission
from app.security import decrypt_pii, encrypt_pii
from app.services.audit import write_audit_log

router = APIRouter(prefix="/api/v1/privacy", tags=["privacy"])


@router.get("/export")
async def export_my_data(
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "privacy:self")
    db_user = (await db.execute(select(User).where(User.id == user.id))).scalar_one()
    orders = (await db.execute(select(Order).where(Order.customer_id == user.id))).scalars().all()
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="privacy.export",
        resource_type="user",
        resource_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "user": {
            "id": db_user.id,
            "email": db_user.email,
            "full_name": db_user.full_name,
            "phone": decrypt_pii(db_user.phone_enc),
        },
        "orders": [
            {
                "id": o.id,
                "external_ref": o.external_ref,
                "status": o.status,
                "drop_address": decrypt_pii(o.drop_address_enc),
                "created_at": o.created_at.isoformat(),
            }
            for o in orders
        ],
    }


@router.delete("/me")
async def delete_my_data(
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "privacy:self")
    db_user = (await db.execute(select(User).where(User.id == user.id))).scalar_one()
    db_user.full_name = "Deleted User"
    db_user.email = f"deleted-{db_user.id}@anonymized.local"
    db_user.phone_enc = encrypt_pii("")
    db_user.is_active = False
    db_user.deleted_at = datetime.now(timezone.utc)
    db_user.token_version += 1

    orders = (await db.execute(select(Order).where(Order.customer_id == user.id))).scalars().all()
    for o in orders:
        o.customer_contact_enc = encrypt_pii("DELETED") or ""
        o.drop_address_enc = encrypt_pii("DELETED") or ""
        o.pickup_address_enc = encrypt_pii("DELETED") or ""

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="privacy.delete",
        resource_type="user",
        resource_id=user.id,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"status": "anonymized", "user_id": user.id}


@router.post("/retention/purge")
async def purge_expired_locations(
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "privacy:manage_org")
    org = (await db.execute(select(Organisation).where(Organisation.id == user.org_id))).scalar_one()
    cutoff = datetime.now(timezone.utc) - timedelta(days=org.location_retention_days)
    result = await db.execute(
        delete(LocationPing).where(LocationPing.org_id == user.org_id, LocationPing.recorded_at < cutoff)
    )
    deleted_count = result.rowcount or 0
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="privacy.retention_purge",
        resource_type="location_pings",
        after_state={"deleted_count": deleted_count, "retention_days": org.location_retention_days},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"deleted_pings": deleted_count, "cutoff": cutoff.isoformat()}
