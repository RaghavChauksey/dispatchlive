import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.geo import estimate_eta_minutes, haversine_meters
from app.models import Assignment, AssignmentOutcome, CodLedger, DispatchDecisionLog, Order, OrderItem, ProofOfDelivery, Rider, StatusEvent, User, Vehicle
from app.rbac import assert_same_org, require_permission
from app.schemas import (
    AssignOrderRequest,
    OrderCreate,
    OrderQuoteRequest,
    OrderRatingRequest,
    OrderUpdate,
    ProofSubmitRequest,
    ProofUploadUrlRequest,
    StatusTransitionRequest,
)
from app.security import decrypt_pii, encrypt_pii, hash_password, mask_phone, verify_password
from app.services.audit import write_audit_log
from app.services.auto_dispatch import schedule_instant_dispatch
from app.services.notifications import send_notification
from app.services.routing_service import compute_fastest_route
from app.services.storage import generate_pod_upload_url
from app.state_machine import ACTIVE_TRACKING_STATUSES, is_valid_transition
from app.ws import ws_hub

import sys as _sys
from pathlib import Path as _Path

_DISPATCH_DIR = str(_Path(__file__).resolve().parents[3] / "dispatch")
if _DISPATCH_DIR not in _sys.path:
    _sys.path.insert(0, _DISPATCH_DIR)
from eligibility import check_eligibility, compute_trip_cost_breakdown  # type: ignore

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


def _serialize_order(o: Order, role: str, include_otp: str | None = None) -> dict:
    is_privileged = role in ("super_admin", "admin", "dispatcher")
    pickup_addr = decrypt_pii(o.pickup_address_enc)
    drop_addr = decrypt_pii(o.drop_address_enc)
    contact = decrypt_pii(o.customer_contact_enc)
    now = datetime.now(timezone.utc)
    sla_due = o.sla_due_at
    if sla_due and sla_due.tzinfo is None:
        sla_due = sla_due.replace(tzinfo=timezone.utc)
    late = bool(sla_due and now > sla_due and o.status not in ("DELIVERED", "FAILED", "CANCELLED"))

    data = {
        "id": o.id,
        "org_id": o.org_id,
        "external_ref": o.external_ref,
        "customer_id": o.customer_id,
        "assigned_rider_id": o.assigned_rider_id,
        "status": o.status,
        "pickup_address": pickup_addr if (is_privileged or role in ("rider", "customer")) else "[masked]",
        "pickup_lat": o.pickup_lat,
        "pickup_lng": o.pickup_lng,
        "drop_address": drop_addr if (is_privileged or role in ("rider", "customer")) else "[masked]",
        "drop_lat": o.drop_lat,
        "drop_lng": o.drop_lng,
        "customer_contact": contact if is_privileged else mask_phone(contact),
        "weight_kg": o.weight_kg,
        "volume_m3": o.volume_m3,
        "fragile": o.fragile,
        "temp_control": o.temp_control,
        "is_bulky": o.is_bulky,
        "narrow_lane": o.narrow_lane,
        "urgency": o.urgency,
        "cod_amount": o.cod_amount,
        "cod_collected": o.cod_collected,
        "estimated_price_inr": o.estimated_price_inr,
        "price_breakdown": o.price_breakdown,
        "notes": o.notes,
        "failure_reason": o.failure_reason,
        "anomaly_flag": o.anomaly_flag,
        "dispatch_queue_state": o.dispatch_queue_state,
        "manual_override": o.manual_override,
        "override_reason": o.override_reason,
        "late_alert": late,
        "sla_due_at": o.sla_due_at.isoformat() if o.sla_due_at else None,
        "eta_minutes": (o.assigned_route.get("eta_min") if isinstance(o.assigned_route, dict) and o.assigned_route.get("eta_min") else estimate_eta_minutes(o.pickup_lat, o.pickup_lng, o.drop_lat, o.drop_lng)),
        "assigned_route": o.assigned_route,
        "customer_rating": o.customer_rating,
        "customer_tip": o.customer_tip,
        "customer_feedback": o.customer_feedback,
        "created_at": o.created_at.isoformat(),
        "updated_at": o.updated_at.isoformat(),
    }
    if include_otp:
        data["delivery_otp"] = include_otp
    return data


async def _get_authorized_order(db: AsyncSession, order_id: str, user: AuthUser) -> Order:
    res = await db.execute(select(Order).where(Order.id == order_id))
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    assert_same_org(user.role, user.org_id, order.org_id)

    if user.role == "rider":
        if not user.rider_id or order.assigned_rider_id != user.rider_id:
            raise HTTPException(status_code=403, detail="Riders can only access orders assigned to them")
    elif user.role == "customer":
        if order.customer_id != user.id:
            raise HTTPException(status_code=403, detail="Customers can only access their own orders")
    return order


@router.get("")
async def list_orders(
    status_filter: str | None = Query(default=None, alias="status"),
    urgency: str | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Order)
    if user.role != "super_admin":
        stmt = stmt.where(Order.org_id == user.org_id)

    if user.role == "rider":
        if not user.rider_id:
            return []
        stmt = stmt.where(Order.assigned_rider_id == user.rider_id)
    elif user.role == "customer":
        stmt = stmt.where(Order.customer_id == user.id)
    else:
        require_permission(user.role, "orders:read_org")

    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    if urgency:
        stmt = stmt.where(Order.urgency == urgency)

    stmt = stmt.order_by(Order.created_at.desc())
    res = await db.execute(stmt)
    return [_serialize_order(o, user.role) for o in res.scalars().all()]


def _choose_quote_vehicle_type(weight_kg: float, temp_control: bool, is_bulky: bool, narrow_lane: bool) -> str:
    if temp_control:
        return "refrigerated_van"
    if is_bulky or weight_kg > 180:
        return "tata_ace" if weight_kg > 450 else "tempo"
    if weight_kg > 35 and not narrow_lane:
        return "tempo"
    if narrow_lane or weight_kg <= 25:
        return "ev_scooter"
    return "motorbike"


async def compute_order_price_quote(
    pickup_lat: float,
    pickup_lng: float,
    drop_lat: float,
    drop_lng: float,
    weight_kg: float = 1.0,
    temp_control: bool = False,
    is_bulky: bool = False,
    narrow_lane: bool = False,
    urgency: str = "normal",
) -> dict:
    fastest = await compute_fastest_route(
        pickup_lat=pickup_lat,
        pickup_lng=pickup_lng,
        drop_lat=drop_lat,
        drop_lng=drop_lng,
    )
    vehicle_type = _choose_quote_vehicle_type(weight_kg, temp_control, is_bulky, narrow_lane)
    breakdown = compute_trip_cost_breakdown(
        vehicle_type=vehicle_type,
        total_km=float(fastest["distance_km"]),
        eta_min=float(fastest["eta_min"]),
        urgency=urgency,
    )
    return {
        "estimated_price_inr": breakdown["total_inr"],
        "vehicle_type": vehicle_type,
        "distance_km": fastest["distance_km"],
        "eta_min": fastest["eta_min"],
        "traffic_label": fastest.get("traffic_label"),
        "source": fastest.get("source"),
        "breakdown": breakdown,
    }


@router.post("/quote")
async def quote_order_price(
    payload: OrderQuoteRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Automatically calculate server-side delivery price before placing an order."""
    require_permission(user.role, "orders:create")
    return await compute_order_price_quote(
        pickup_lat=payload.pickup_lat,
        pickup_lng=payload.pickup_lng,
        drop_lat=payload.drop_lat,
        drop_lng=payload.drop_lng,
        weight_kg=payload.weight_kg,
        temp_control=payload.temp_control,
        is_bulky=payload.is_bulky,
        narrow_lane=payload.narrow_lane,
        urgency=payload.urgency,
    )


@router.post("", status_code=201)
async def create_order(
    payload: OrderCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orders:create")
    customer_id = user.id if user.role == "customer" else (payload.customer_id or user.id)
    cust_res = await db.execute(select(User).where(User.id == customer_id))
    cust = cust_res.scalar_one_or_none()
    if not cust:
        raise HTTPException(status_code=404, detail="Customer not found")
    assert_same_org(user.role, user.org_id, cust.org_id)

    quote = await compute_order_price_quote(
        pickup_lat=payload.pickup_lat,
        pickup_lng=payload.pickup_lng,
        drop_lat=payload.drop_lat,
        drop_lng=payload.drop_lng,
        weight_kg=payload.weight_kg,
        temp_control=payload.temp_control,
        is_bulky=payload.is_bulky,
        narrow_lane=payload.narrow_lane,
        urgency=payload.urgency,
    )

    otp_plain = f"{secrets.randbelow(900000) + 100000}"
    order = Order(
        org_id=user.org_id,
        external_ref=payload.external_ref or f"ORD-{uuid.uuid4().hex[:8].upper()}",
        customer_id=customer_id,
        status="CREATED",
        pickup_address_enc=encrypt_pii(payload.pickup_address) or "",
        pickup_lat=payload.pickup_lat,
        pickup_lng=payload.pickup_lng,
        drop_address_enc=encrypt_pii(payload.drop_address) or "",
        drop_lat=payload.drop_lat,
        drop_lng=payload.drop_lng,
        customer_contact_enc=encrypt_pii(payload.customer_contact) or "",
        weight_kg=payload.weight_kg,
        volume_m3=payload.volume_m3,
        fragile=payload.fragile,
        temp_control=payload.temp_control,
        is_bulky=payload.is_bulky,
        narrow_lane=payload.narrow_lane,
        urgency=payload.urgency,
        cod_amount=payload.cod_amount,
        estimated_price_inr=quote["estimated_price_inr"],
        price_breakdown=quote["breakdown"],
        otp_hash=hash_password(otp_plain),
        notes=payload.notes,
        sla_due_at=datetime.now(timezone.utc) + timedelta(minutes=payload.sla_minutes),
    )
    db.add(order)
    await db.flush()

    for item in payload.items:
        db.add(
            OrderItem(
                org_id=user.org_id,
                order_id=order.id,
                sku=item.sku,
                description=item.description,
                quantity=item.quantity,
                weight_kg=item.weight_kg,
            )
        )

    db.add(
        StatusEvent(
            org_id=user.org_id,
            order_id=order.id,
            from_status=None,
            to_status="CREATED",
            actor_id=user.id,
            device_id=user.device_id,
        )
    )
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="order.create",
        resource_type="order",
        resource_id=order.id,
        after_state={"external_ref": order.external_ref, "status": "CREATED", "cod_amount": order.cod_amount},
        ip_address=request.client.host if request.client else None,
        device_id=user.device_id,
    )
    await db.commit()
    await db.refresh(order)
    if str(order.urgency).lower() == "instant":
        schedule_instant_dispatch(order.org_id, order.id)
    return _serialize_order(order, user.role, include_otp=otp_plain)


@router.get("/{order_id}")
async def get_order(order_id: str, user: AuthUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    order = await _get_authorized_order(db, order_id, user)
    events_res = await db.execute(
        select(StatusEvent).where(StatusEvent.order_id == order.id).order_by(StatusEvent.created_at.asc())
    )
    events = [
        {
            "from_status": e.from_status,
            "to_status": e.to_status,
            "actor_id": e.actor_id,
            "device_id": e.device_id,
            "lat": e.lat,
            "lng": e.lng,
            "reason": e.reason,
            "created_at": e.created_at.isoformat(),
        }
        for e in events_res.scalars().all()
    ]
    data = _serialize_order(order, user.role)
    data["events"] = events
    return data


@router.patch("/{order_id}")
async def update_order(
    order_id: str,
    payload: OrderUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orders:edit")
    order = await _get_authorized_order(db, order_id, user)
    before = {"status": order.status, "urgency": order.urgency, "weight_kg": order.weight_kg}
    if payload.pickup_address is not None:
        order.pickup_address_enc = encrypt_pii(payload.pickup_address) or ""
    if payload.drop_address is not None:
        order.drop_address_enc = encrypt_pii(payload.drop_address) or ""
    if payload.weight_kg is not None:
        order.weight_kg = payload.weight_kg
    if payload.volume_m3 is not None:
        order.volume_m3 = payload.volume_m3
    if payload.fragile is not None:
        order.fragile = payload.fragile
    if payload.temp_control is not None:
        order.temp_control = payload.temp_control
    if payload.is_bulky is not None:
        order.is_bulky = payload.is_bulky
    if payload.narrow_lane is not None:
        order.narrow_lane = payload.narrow_lane
    if payload.urgency is not None:
        order.urgency = payload.urgency
    if payload.notes is not None:
        order.notes = payload.notes

    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="order.update",
        resource_type="order",
        resource_id=order.id,
        before_state=before,
        after_state={"status": order.status, "urgency": order.urgency, "weight_kg": order.weight_kg},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return _serialize_order(order, user.role)


@router.post("/{order_id}/assign")
async def assign_order(
    order_id: str,
    payload: AssignOrderRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orders:assign")
    order = await _get_authorized_order(db, order_id, user)
    rider_res = await db.execute(select(Rider).where(Rider.id == payload.rider_id))
    rider = rider_res.scalar_one_or_none()
    if not rider:
        raise HTTPException(status_code=404, detail="Rider not found")
    assert_same_org(user.role, order.org_id, rider.org_id)

    is_override = bool(payload.override) or (order.status in ("ASSIGNED", "ACCEPTED") and order.assigned_rider_id is not None)
    clean_override_reason = (payload.override_reason or payload.reason or "").strip()

    if is_override:
        if user.role not in ("admin", "super_admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Manual override is restricted to admin and super_admin roles",
            )
        if not clean_override_reason:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Manual override requires a non-empty reason",
            )
    elif not is_valid_transition(order.status, "ASSIGNED"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot assign order in status '{order.status}'",
        )

    # Single shared eligibility check (same rules as AI/ML & OR-Tools!)
    vehicle = (await db.execute(select(Vehicle).where(Vehicle.id == rider.vehicle_id))).scalar_one_or_none() if rider.vehicle_id else None
    rider_ctx = {
        "on_shift": rider.on_shift,
        "vehicle_type": vehicle.vehicle_type if vehicle else "ev_scooter",
        "capacity_kg": vehicle.capacity_kg if vehicle else 50.0,
        "capacity_vol": vehicle.capacity_vol if vehicle else 1.0,
        "cold_chain": vehicle.cold_chain if vehicle else False,
        "trust_score": rider.trust_score,
        "cod_cap": rider.cod_cap,
        "current_cod": rider.current_cod,
        "shift_hours_limit": rider.shift_hours_limit,
    }
    order_ctx = {
        "weight_kg": order.weight_kg,
        "volume_m3": order.volume_m3,
        "fragile": order.fragile,
        "temp_control": order.temp_control,
        "is_bulky": order.is_bulky,
        "narrow_lane": order.narrow_lane,
        "cod_amount": order.cod_amount,
    }
    violations = check_eligibility(rider_ctx, order_ctx)
    if violations and not is_override:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Rider ineligible for this order: " + "; ".join(violations),
        )

    prev_status = order.status
    prev_rider = order.assigned_rider_id
    fastest_route = await compute_fastest_route(
        pickup_lat=order.pickup_lat,
        pickup_lng=order.pickup_lng,
        drop_lat=order.drop_lat,
        drop_lng=order.drop_lng,
        rider_lat=rider.last_lat,
        rider_lng=rider.last_lng,
    )
    cost_bd = compute_trip_cost_breakdown(
        rider_ctx["vehicle_type"],
        fastest_route["distance_km"],
        fastest_route["eta_min"],
        urgency=order.urgency,
        cost_override={
            "base_fare_inr": vehicle.base_fare_inr if vehicle else None,
            "cost_per_km_inr": vehicle.cost_per_km_inr if vehicle else None,
            "cost_per_min_inr": vehicle.cost_per_min_inr if vehicle else None,
        },
    )
    order.assigned_rider_id = rider.id
    order.status = "ASSIGNED"
    order.assigned_route = fastest_route
    order.dispatch_queue_state = "assigned"
    if is_override:
        order.manual_override = True
        order.override_reason = clean_override_reason
        order.anomaly_flag = True

    decision_mode = "manual_override" if is_override else "manual"
    db.add(
        Assignment(
            org_id=order.org_id,
            order_id=order.id,
            rider_id=rider.id,
            assigned_by=user.id,
            status="active",
            reason=clean_override_reason if is_override else (payload.reason or "manual assignment"),
        )
    )
    db.add(
        DispatchDecisionLog(
            org_id=order.org_id,
            order_id=order.id,
            rider_id=rider.id,
            chosen_vehicle_type=rider_ctx["vehicle_type"],
            mode=decision_mode,
            solver_used=decision_mode,
            model_version=None,
            predicted_score=None,
            predicted_eta_min=fastest_route["eta_min"],
            route_id=fastest_route["route_id"],
            route_summary={
                "distance_km": fastest_route["distance_km"],
                "eta_min": fastest_route["eta_min"],
                "source": fastest_route["source"],
                "traffic_label": fastest_route["traffic_label"],
                "includes_rider_approach": fastest_route["includes_rider_approach"],
            },
            cost_breakdown=cost_bd,
            safety_gates_fired=(violations if violations else (["admin_override"] if is_override else None)),
            override_reason=(clean_override_reason if is_override else None),
            reason=clean_override_reason if is_override else (payload.reason or "Manual allotment by admin/dispatcher"),
            decided_by=user.id,
        )
    )
    db.add(
        StatusEvent(
            org_id=order.org_id,
            order_id=order.id,
            from_status=prev_status,
            to_status="ASSIGNED",
            actor_id=user.id,
            device_id=user.device_id,
            reason=payload.reason,
        )
    )
    await send_notification(
        db,
        org_id=order.org_id,
        user_id=rider.user_id,
        channel="fcm",
        event_type="order.assigned",
        destination="push-token",
        payload={"order_id": order.id, "external_ref": order.external_ref},
    )
    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="order.manual_override" if is_override else "order.assign",
        resource_type="order",
        resource_id=order.id,
        before_state={"status": prev_status, "rider_id": prev_rider},
        after_state={
            "status": "ASSIGNED",
            "rider_id": rider.id,
            "manual_override": is_override,
            "override_reason": clean_override_reason if is_override else None,
            "violations_overridden": violations if (is_override and violations) else [],
        },
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await ws_hub.broadcast_order_event(
        order.org_id,
        order.id,
        rider.id,
        order.customer_id,
        {"order_id": order.id, "status": "ASSIGNED", "rider_id": rider.id, "assigned_route": fastest_route},
    )
    return _serialize_order(order, user.role)


@router.post("/{order_id}/cancel")
async def cancel_order(
    order_id: str,
    request: Request,
    reason: str = "Cancelled by dispatcher",
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orders:cancel")
    order = await _get_authorized_order(db, order_id, user)
    if not is_valid_transition(order.status, "CANCELLED"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel order in status '{order.status}'",
        )
    prev = order.status
    order.status = "CANCELLED"
    order.failure_reason = reason
    db.add(
        StatusEvent(
            org_id=order.org_id,
            order_id=order.id,
            from_status=prev,
            to_status="CANCELLED",
            actor_id=user.id,
            reason=reason,
        )
    )
    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="order.cancel",
        resource_type="order",
        resource_id=order.id,
        before_state={"status": prev},
        after_state={"status": "CANCELLED", "reason": reason},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await ws_hub.broadcast_order_event(
        order.org_id,
        order.id,
        order.assigned_rider_id,
        order.customer_id,
        {"order_id": order.id, "status": "CANCELLED", "rider_id": order.assigned_rider_id},
    )
    return _serialize_order(order, user.role)


@router.post("/{order_id}/proof/upload-url")
async def get_proof_upload_url(
    order_id: str,
    payload: ProofUploadUrlRequest,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "pod:submit")
    order = await _get_authorized_order(db, order_id, user)
    return generate_pod_upload_url(order.org_id, order.id, payload.filename, payload.content_type)


@router.post("/{order_id}/proof", status_code=201)
async def submit_proof(
    order_id: str,
    payload: ProofSubmitRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "pod:submit")
    order = await _get_authorized_order(db, order_id, user)

    if payload.proof_type not in ("otp", "photo", "signature"):
        raise HTTPException(status_code=400, detail="proof_type must be otp, photo, or signature")

    otp_ok = False
    if payload.proof_type == "otp":
        if not payload.otp or not order.otp_hash or not verify_password(payload.otp, order.otp_hash):
            raise HTTPException(status_code=400, detail="Invalid delivery OTP")
        otp_ok = True
    elif payload.proof_type == "photo" and not payload.s3_key:
        raise HTTPException(status_code=400, detail="s3_key required for photo proof")
    elif payload.proof_type == "signature" and not payload.signature_data:
        raise HTTPException(status_code=400, detail="signature_data required for signature proof")

    far_anomaly = False
    if payload.lat is not None and payload.lng is not None:
        dist = haversine_meters(payload.lat, payload.lng, order.drop_lat, order.drop_lng)
        if dist > get_settings().geofence_radius_meters * 3:  # > 150m flagged as anomaly
            far_anomaly = True
            order.anomaly_flag = True

    pod = ProofOfDelivery(
        org_id=order.org_id,
        order_id=order.id,
        proof_type=payload.proof_type,
        s3_key=payload.s3_key,
        signature_data=payload.signature_data,
        otp_verified=otp_ok,
        cod_confirmed=payload.cod_confirmed,
        lat=payload.lat,
        lng=payload.lng,
        far_from_drop_anomaly=far_anomaly,
        submitted_by=user.id,
    )
    db.add(pod)
    if order.cod_amount > 0 and payload.cod_confirmed:
        order.cod_collected = True
        if order.assigned_rider_id:
            db.add(
                CodLedger(
                    org_id=order.org_id,
                    rider_id=order.assigned_rider_id,
                    order_id=order.id,
                    amount=order.cod_amount,
                    entry_type="collected",
                    verified_by=user.id,
                )
            )
            r_res = await db.execute(select(Rider).where(Rider.id == order.assigned_rider_id))
            r = r_res.scalar_one_or_none()
            if r:
                r.current_cod += order.cod_amount

    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="pod.submit",
        resource_type="proof_of_delivery",
        resource_id=order.id,
        after_state={"proof_type": payload.proof_type, "far_from_drop_anomaly": far_anomaly, "cod_confirmed": payload.cod_confirmed},
        ip_address=request.client.host if request.client else None,
        device_id=user.device_id,
    )
    await db.commit()
    return {"id": pod.id, "proof_type": pod.proof_type, "far_from_drop_anomaly": far_anomaly, "cod_confirmed": pod.cod_confirmed}


@router.post("/{order_id}/status")
async def transition_status(
    order_id: str,
    payload: StatusTransitionRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orders:transition")
    order = await _get_authorized_order(db, order_id, user)
    target = payload.to_status.upper().strip()

    if not is_valid_transition(order.status, target):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid state transition from '{order.status}' to '{target}'",
        )

    if target == "FAILED" and not payload.reason:
        raise HTTPException(status_code=400, detail="Failure reason is required for FAILED status")

    # Inline proof support when transitioning directly to DELIVERED
    if target == "DELIVERED":
        if payload.otp or payload.photo_s3_key or payload.signature_data:
            p_type = "otp" if payload.otp else ("photo" if payload.photo_s3_key else "signature")
            if p_type == "otp" and (not order.otp_hash or not verify_password(payload.otp or "", order.otp_hash)):
                raise HTTPException(status_code=400, detail="Invalid delivery OTP")
            far = False
            if payload.lat is not None and payload.lng is not None:
                if haversine_meters(payload.lat, payload.lng, order.drop_lat, order.drop_lng) > get_settings().geofence_radius_meters * 3:
                    far = True
                    order.anomaly_flag = True
            db.add(
                ProofOfDelivery(
                    org_id=order.org_id,
                    order_id=order.id,
                    proof_type=p_type,
                    s3_key=payload.photo_s3_key,
                    signature_data=payload.signature_data,
                    otp_verified=(p_type == "otp"),
                    cod_confirmed=payload.cod_confirmed,
                    lat=payload.lat,
                    lng=payload.lng,
                    far_from_drop_anomaly=far,
                    submitted_by=user.id,
                )
            )
            if order.cod_amount > 0 and payload.cod_confirmed:
                order.cod_collected = True

        pod_res = await db.execute(select(ProofOfDelivery).where(ProofOfDelivery.order_id == order.id))
        if not pod_res.scalars().first():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="DELIVERED requires proof of delivery (OTP, photo, or signature)",
            )
        if order.cod_amount > 0 and not (order.cod_collected or payload.cod_confirmed):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="COD cash collection confirmation required before DELIVERED",
            )
        if order.cod_amount > 0 and not order.cod_collected and payload.cod_confirmed:
            order.cod_collected = True
            if order.assigned_rider_id:
                db.add(
                    CodLedger(
                        org_id=order.org_id,
                        rider_id=order.assigned_rider_id,
                        order_id=order.id,
                        amount=order.cod_amount,
                        entry_type="collected",
                        verified_by=user.id,
                    )
                )

        if payload.lat is not None and payload.lng is not None:
            dist = haversine_meters(payload.lat, payload.lng, order.drop_lat, order.drop_lng)
            if dist > get_settings().geofence_radius_meters * 3:
                order.anomaly_flag = True

    prev = order.status
    order.status = target
    if target == "FAILED":
        order.failure_reason = payload.reason

    db.add(
        StatusEvent(
            org_id=order.org_id,
            order_id=order.id,
            from_status=prev,
            to_status=target,
            actor_id=user.id,
            device_id=payload.device_id or user.device_id,
            lat=payload.lat,
            lng=payload.lng,
            reason=payload.reason,
        )
    )

    # Notify customer via simulated SNS/SES
    cust_res = await db.execute(select(User).where(User.id == order.customer_id))
    cust = cust_res.scalar_one_or_none()
    if cust:
        await send_notification(
            db,
            org_id=order.org_id,
            user_id=cust.id,
            channel="sms",
            event_type=f"order.{target.lower()}",
            destination=decrypt_pii(order.customer_contact_enc) or "",
            payload={"order_id": order.id, "status": target},
        )

    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="order.status_transition",
        resource_type="order",
        resource_id=order.id,
        before_state={"status": prev},
        after_state={"status": target, "anomaly_flag": order.anomaly_flag},
        ip_address=request.client.host if request.client else None,
        device_id=payload.device_id or user.device_id,
    )

    if target in ("DELIVERED", "FAILED", "CANCELLED"):
        last_log = (
            await db.execute(
                select(DispatchDecisionLog)
                .where(DispatchDecisionLog.order_id == order.id)
                .order_by(DispatchDecisionLog.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        now_utc = datetime.now(timezone.utc)
        created_ts = order.created_at if order.created_at.tzinfo else order.created_at.replace(tzinfo=timezone.utc)
        sla_ts = order.sla_due_at
        if sla_ts and sla_ts.tzinfo is None:
            sla_ts = sla_ts.replace(tzinfo=timezone.utc)
        db.add(
            AssignmentOutcome(
                org_id=order.org_id,
                decision_log_id=last_log.id if last_log else None,
                order_id=order.id,
                rider_id=order.assigned_rider_id,
                final_status=target,
                actual_duration_min=round((now_utc - created_ts).total_seconds() / 60.0, 2),
                on_time=(sla_ts is None or now_utc <= sla_ts) if target == "DELIVERED" else False,
                failure_reason=payload.reason if target in ("FAILED", "CANCELLED") else None,
            )
        )
    await db.commit()

    await ws_hub.broadcast_order_event(
        order.org_id,
        order.id,
        order.assigned_rider_id,
        order.customer_id,
        {"order_id": order.id, "status": target, "rider_id": order.assigned_rider_id},
    )
    return _serialize_order(order, user.role)


@router.post("/{order_id}/refresh-route")
async def refresh_order_route(
    order_id: str,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Recompute an active order's fastest route against live traffic (TomTom/OSRM)."""
    order = await _get_authorized_order(db, order_id, user)
    if order.status in ("DELIVERED", "FAILED", "CANCELLED"):
        raise HTTPException(status_code=409, detail=f"Cannot refresh route for terminal status '{order.status}'")
    rider = (
        (await db.execute(select(Rider).where(Rider.id == order.assigned_rider_id))).scalar_one_or_none()
        if order.assigned_rider_id
        else None
    )
    fastest = await compute_fastest_route(
        pickup_lat=order.pickup_lat,
        pickup_lng=order.pickup_lng,
        drop_lat=order.drop_lat,
        drop_lng=order.drop_lng,
        rider_lat=rider.last_lat if rider else None,
        rider_lng=rider.last_lng if rider else None,
    )
    order.assigned_route = fastest
    await db.commit()
    await ws_hub.broadcast_order_event(
        order.org_id,
        order.id,
        order.assigned_rider_id,
        order.customer_id,
        {"order_id": order.id, "status": order.status, "rider_id": order.assigned_rider_id, "assigned_route": fastest},
    )
    return {"order_id": order.id, "assigned_route": fastest}


@router.get("/{order_id}/tracking")
async def customer_track_order(
    order_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    order = await _get_authorized_order(db, order_id, user)
    rider_location = None
    eta = None

    if order.assigned_rider_id and order.status in ACTIVE_TRACKING_STATUSES:
        r_res = await db.execute(select(Rider).where(Rider.id == order.assigned_rider_id))
        rider = r_res.scalar_one_or_none()
        if rider and rider.last_lat is not None and rider.last_lng is not None:
            rider_location = {
                "lat": rider.last_lat,
                "lng": rider.last_lng,
                "updated_at": rider.last_ping_at.isoformat() if rider.last_ping_at else None,
            }
            eta = estimate_eta_minutes(rider.last_lat, rider.last_lng, order.drop_lat, order.drop_lng)
            await write_audit_log(
                db,
                org_id=order.org_id,
                actor_id=user.id,
                actor_role=user.role,
                action="location.view",
                resource_type="rider",
                resource_id=rider.id,
                after_state={"order_id": order.id},
                ip_address=request.client.host if request.client else None,
            )
            await db.commit()

    return {
        "order_id": order.id,
        "external_ref": order.external_ref,
        "status": order.status,
        "tracking_active": order.status in ACTIVE_TRACKING_STATUSES,
        "pickup": {"lat": order.pickup_lat, "lng": order.pickup_lng},
        "drop": {"lat": order.drop_lat, "lng": order.drop_lng},
        "rider_location": rider_location,
        "assigned_route": order.assigned_route,
        "eta_minutes": (order.assigned_route.get("eta_min") if isinstance(order.assigned_route, dict) and order.assigned_route.get("eta_min") else eta),
    }


@router.post("/{order_id}/rate")
async def rate_order(
    order_id: str,
    payload: OrderRatingRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    order = await _get_authorized_order(db, order_id, user)
    if user.role not in ("customer", "super_admin"):
        raise HTTPException(status_code=403, detail="Only the customer can rate an order")
    if order.status != "DELIVERED":
        raise HTTPException(status_code=409, detail="Order can only be rated after delivery")

    order.customer_rating = payload.rating
    order.customer_tip = payload.tip
    order.customer_feedback = payload.feedback
    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="order.rate",
        resource_type="order",
        resource_id=order.id,
        after_state={"rating": payload.rating, "tip": payload.tip},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"order_id": order.id, "rating": order.customer_rating, "tip": order.customer_tip, "feedback": order.customer_feedback}
