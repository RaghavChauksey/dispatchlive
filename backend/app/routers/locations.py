from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.geo import haversine_meters
from app.models import LocationPing, Order, Rider
from app.rbac import assert_same_org, require_permission
from app.schemas import LocationBatchIn
from app.services.audit import write_audit_log
from app.services.redis_store import location_cache
from app.state_machine import ACTIVE_TRACKING_STATUSES
from app.ws import ws_hub

router = APIRouter(prefix="/api/v1/locations", tags=["locations"])


@router.post("/batch", status_code=201)
async def ingest_location_batch(
    payload: LocationBatchIn,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "location:ingest")
    if not user.rider_id:
        raise HTTPException(status_code=403, detail="Rider profile required")
    if payload.rider_id and payload.rider_id != user.rider_id:
        raise HTTPException(status_code=403, detail="Cannot submit GPS pings for another rider")

    res = await db.execute(select(Rider).where(Rider.id == user.rider_id))
    rider = res.scalar_one_or_none()
    if not rider:
        raise HTTPException(status_code=404, detail="Rider not found")
    if not rider.on_shift:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Location tracking is only allowed while rider is on shift",
        )

    settings = get_settings()
    rider_id = rider.id
    rider_org_id = rider.org_id
    rider_status = rider.status
    inserted = 0
    duplicates = 0
    latest_ping_data: dict | None = None

    for p in sorted(payload.pings, key=lambda x: x.seq):
        exists_res = await db.execute(
            select(LocationPing.id).where(LocationPing.rider_id == rider_id, LocationPing.seq == p.seq)
        )
        if exists_res.scalar_one_or_none():
            duplicates += 1
            continue
        rec_at = p.recorded_at if p.recorded_at.tzinfo else p.recorded_at.replace(tzinfo=timezone.utc)
        ping = LocationPing(
            org_id=rider_org_id,
            rider_id=rider_id,
            seq=p.seq,
            lat=p.lat,
            lng=p.lng,
            accuracy_m=p.accuracy_m,
            speed_mps=p.speed_mps,
            heading=p.heading,
            battery_pct=p.battery_pct,
            recorded_at=rec_at,
        )
        try:
            async with db.begin_nested():
                db.add(ping)
                await db.flush()
            inserted += 1
            latest_ping_data = {
                "seq": p.seq,
                "lat": p.lat,
                "lng": p.lng,
                "speed_mps": p.speed_mps,
                "heading": p.heading,
                "battery_pct": p.battery_pct,
                "recorded_at": rec_at,
            }
        except IntegrityError:
            duplicates += 1

    geofence_suggestions: list[dict] = []
    if latest_ping_data is not None:
        rider.last_lat = latest_ping_data["lat"]
        rider.last_lng = latest_ping_data["lng"]
        rider.last_ping_at = latest_ping_data["recorded_at"]

        pos_payload = {
            "rider_id": rider_id,
            "org_id": rider_org_id,
            "seq": latest_ping_data["seq"],
            "lat": latest_ping_data["lat"],
            "lng": latest_ping_data["lng"],
            "speed_mps": latest_ping_data["speed_mps"],
            "heading": latest_ping_data["heading"],
            "battery_pct": latest_ping_data["battery_pct"],
            "status": rider_status,
            "recorded_at": latest_ping_data["recorded_at"].isoformat(),
        }
        await location_cache.set_rider_position(rider_org_id, rider_id, pos_payload)

        # Geofence auto-suggestions within 50m for active assigned orders
        ord_res = await db.execute(
            select(Order).where(
                Order.assigned_rider_id == rider_id,
                Order.status.in_(ACTIVE_TRACKING_STATUSES),
            )
        )
        for o in ord_res.scalars().all():
            if o.status == "ACCEPTED":
                dist = haversine_meters(latest_ping_data["lat"], latest_ping_data["lng"], o.pickup_lat, o.pickup_lng)
                if dist <= settings.geofence_radius_meters:
                    geofence_suggestions.append(
                        {"order_id": o.id, "suggested_status": "ARRIVED_PICKUP", "distance_m": round(dist, 1)}
                    )
            elif o.status in ("PICKED_UP", "IN_TRANSIT"):
                dist = haversine_meters(latest_ping_data["lat"], latest_ping_data["lng"], o.drop_lat, o.drop_lng)
                if dist <= settings.geofence_radius_meters:
                    geofence_suggestions.append(
                        {"order_id": o.id, "suggested_status": "ARRIVED_DROP", "distance_m": round(dist, 1)}
                    )

        await db.commit()
        await ws_hub.broadcast_location(rider_org_id, rider_id, pos_payload)
    else:
        await db.commit()

    return {
        "inserted": inserted,
        "duplicates": duplicates,
        "geofence_suggestions": geofence_suggestions,
    }


@router.get("/latest")
async def get_latest_locations(
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role == "rider":
        if not user.rider_id:
            return []
        res = await db.execute(select(Rider).where(Rider.id == user.rider_id))
        riders = list(res.scalars().all())
    else:
        require_permission(user.role, "location:read_org")
        stmt = select(Rider)
        if user.role != "super_admin":
            stmt = stmt.where(Rider.org_id == user.org_id)
        res = await db.execute(stmt)
        riders = list(res.scalars().all())

    now = datetime.now(timezone.utc)
    stale_after = get_settings().stale_gps_seconds
    cached = await location_cache.get_org_positions(user.org_id)

    out = []
    for r in riders:
        pos = cached.get(r.id)
        lat = pos["lat"] if pos else r.last_lat
        lng = pos["lng"] if pos else r.last_lng
        last_ts = r.last_ping_at
        if last_ts and last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)
        age_sec = (now - last_ts).total_seconds() if last_ts else None
        stale = bool(r.on_shift and (age_sec is None or age_sec > stale_after))
        out.append(
            {
                "rider_id": r.id,
                "on_shift": r.on_shift,
                "status": r.status,
                "lat": lat,
                "lng": lng,
                "last_ping_at": last_ts.isoformat() if last_ts else None,
                "age_seconds": round(age_sec, 1) if age_sec is not None else None,
                "stale_gps_alert": stale,
            }
        )

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="location.view_batch",
        resource_type="rider",
        after_state={"count": len(out)},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return out


@router.get("/riders/{rider_id}/history")
async def get_rider_history(
    rider_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role == "rider":
        if user.rider_id != rider_id:
            raise HTTPException(status_code=403, detail="Riders cannot view other riders' locations")
    else:
        require_permission(user.role, "location:read_org")

    r_res = await db.execute(select(Rider).where(Rider.id == rider_id))
    rider = r_res.scalar_one_or_none()
    if not rider:
        raise HTTPException(status_code=404, detail="Rider not found")
    assert_same_org(user.role, user.org_id, rider.org_id)

    res = await db.execute(
        select(LocationPing)
        .where(LocationPing.rider_id == rider_id)
        .order_by(LocationPing.recorded_at.desc())
        .limit(limit)
    )
    return [
        {
            "seq": p.seq,
            "lat": p.lat,
            "lng": p.lng,
            "speed_mps": p.speed_mps,
            "battery_pct": p.battery_pct,
            "recorded_at": p.recorded_at.isoformat(),
        }
        for p in res.scalars().all()
    ]
