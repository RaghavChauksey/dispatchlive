from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.db import get_db
from app.models import Notification, Rider
from app.rbac import assert_same_org
from app.services.audit import write_audit_log
from app.ws import ws_hub

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


class SosRequest(BaseModel):
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    message: str = Field(default="Emergency SOS triggered by rider", max_length=300)


@router.get("")
async def list_notifications(
    limit: int = Query(default=50, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Notification)
    if user.role == "super_admin":
        pass
    elif user.role in ("admin", "dispatcher", "auditor"):
        stmt = stmt.where(Notification.org_id == user.org_id)
    else:
        # Riders and customers only see notifications addressed to them
        stmt = stmt.where(Notification.org_id == user.org_id, Notification.user_id == user.id)

    stmt = stmt.order_by(Notification.created_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": n.id,
            "channel": n.channel,
            "event_type": n.event_type,
            "destination_masked": n.destination_masked,
            "status": n.status,
            "payload": n.payload or {},
            "created_at": n.created_at.isoformat(),
        }
        for n in rows
    ]


@router.post("/sos", status_code=201)
async def trigger_sos(
    payload: SosRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role not in ("rider", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Only riders or admins can trigger SOS alerts")

    lat, lng = payload.lat, payload.lng
    rider_id = user.rider_id
    if rider_id and (lat is None or lng is None):
        r = (await db.execute(select(Rider).where(Rider.id == rider_id))).scalar_one_or_none()
        if r:
            lat = lat if lat is not None else r.last_lat
            lng = lng if lng is not None else r.last_lng

    notif_payload = {
        "severity": "critical",
        "rider_id": rider_id,
        "rider_name": user.full_name,
        "rider_email": user.email,
        "lat": lat,
        "lng": lng,
        "message": payload.message,
    }
    notif = Notification(
        org_id=user.org_id,
        user_id=user.id,
        channel="sos",
        event_type="rider.sos",
        destination_masked="dispatch-alert",
        payload=notif_payload,
        status="unread",
    )
    db.add(notif)
    await db.flush()

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="rider.sos",
        resource_type="notification",
        resource_id=notif.id,
        after_state=notif_payload,
        ip_address=request.client.host if request.client else None,
        device_id=user.device_id,
    )
    await db.commit()

    await ws_hub.broadcast_order_event(
        user.org_id,
        notif.id,
        rider_id,
        user.id,
        {"type": "sos_alert", "notification_id": notif.id, **notif_payload},
    )
    return {
        "id": notif.id,
        "channel": notif.channel,
        "event_type": notif.event_type,
        "status": notif.status,
        "payload": notif_payload,
        "created_at": notif.created_at.isoformat(),
    }


@router.post("/{notif_id}/read")
async def mark_notification_read(
    notif_id: str,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    notif = (await db.execute(select(Notification).where(Notification.id == notif_id))).scalar_one_or_none()
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found")
    assert_same_org(user.role, user.org_id, notif.org_id)
    if user.role not in ("super_admin", "admin", "dispatcher") and notif.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not allowed to modify this notification")

    notif.status = "read"
    await db.commit()
    return {"id": notif.id, "status": "read"}


@router.post("/read-all")
async def mark_all_notifications_read(
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Notification).where(Notification.org_id == user.org_id, Notification.status != "read")
    if user.role not in ("super_admin", "admin", "dispatcher"):
        stmt = stmt.where(Notification.user_id == user.id)
    rows = (await db.execute(stmt)).scalars().all()
    for n in rows:
        n.status = "read"
    await db.commit()
    return {"marked_read": len(rows)}
