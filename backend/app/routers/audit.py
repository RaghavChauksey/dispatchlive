from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.db import get_db
from app.models import AuditLog
from app.rbac import require_permission

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


@router.get("")
async def list_audit_logs(
    action: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "audit:read")
    stmt = select(AuditLog)
    if user.role != "super_admin":
        stmt = stmt.where(AuditLog.org_id == user.org_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    stmt = stmt.order_by(AuditLog.created_at.desc()).limit(limit)
    res = await db.execute(stmt)
    return [
        {
            "id": a.id,
            "org_id": a.org_id,
            "actor_id": a.actor_id,
            "actor_role": a.actor_role,
            "action": a.action,
            "resource_type": a.resource_type,
            "resource_id": a.resource_id,
            "before_state": a.before_state,
            "after_state": a.after_state,
            "ip_address": a.ip_address,
            "device_id": a.device_id,
            "created_at": a.created_at.isoformat(),
        }
        for a in res.scalars().all()
    ]


@router.put("/{audit_id}")
@router.patch("/{audit_id}")
@router.delete("/{audit_id}")
async def block_audit_mutation(audit_id: str, user: AuthUser = Depends(get_current_user)):
    raise HTTPException(status_code=403, detail="audit_logs is append-only; modification and deletion are forbidden")
