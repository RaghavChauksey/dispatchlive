from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.db import get_db
from app.models import Assignment, AssignmentOutcome, DispatchDecisionLog, DispatchOffer, ModelVersion, Order, Organisation, Rider, StatusEvent, User, Vehicle
from app.rbac import assert_same_org, require_permission
from app.schemas import DispatchApproveRequest, DispatchOfferRejectRequest, DispatchPauseRequest, DispatchSuggestRequest, ModelVersionCreate
from app.services.audit import write_audit_log
from app.services.auto_dispatch import (
    compute_active_rider_loads,
    is_org_auto_paused,
    reoffer_order_now,
    run_auto_dispatch_tick,
    set_org_auto_paused,
)
from app.services.dispatch_client import fetch_model_info, request_dispatch_suggestions
from app.services.redis_store import location_cache
from app.services.routing_service import compute_fastest_route, compute_road_matrix
from app.state_machine import ACTIVE_TRACKING_STATUSES
from app.ws import ws_hub

router = APIRouter(prefix="/api/v1/dispatch", tags=["dispatch"])


async def _gather_problem(db: AsyncSession, org_id: str, order_ids: list[str] | None = None):
    ord_stmt = select(Order).where(Order.org_id == org_id, Order.status == "CREATED")
    if order_ids:
        ord_stmt = ord_stmt.where(Order.id.in_(order_ids))
    orders = list((await db.execute(ord_stmt)).scalars().all())

    riders = list((await db.execute(select(Rider).where(Rider.org_id == org_id, Rider.on_shift == True))).scalars().all())  # noqa: E712
    cached = await location_cache.get_org_positions(org_id)
    rider_loads = await compute_active_rider_loads(db, org_id)

    engine_orders = [
        {
            "id": o.id,
            "pickup_lat": o.pickup_lat,
            "pickup_lng": o.pickup_lng,
            "drop_lat": o.drop_lat,
            "drop_lng": o.drop_lng,
            "weight_kg": o.weight_kg,
            "volume_m3": o.volume_m3,
            "fragile": o.fragile,
            "temp_control": o.temp_control,
            "is_bulky": o.is_bulky,
            "narrow_lane": o.narrow_lane,
            "urgency": o.urgency,
            "cod_amount": o.cod_amount,
        }
        for o in orders
    ]

    engine_riders = []
    for r in riders:
        u = (await db.execute(select(User).where(User.id == r.user_id))).scalar_one_or_none()
        v = (await db.execute(select(Vehicle).where(Vehicle.id == r.vehicle_id))).scalar_one_or_none() if r.vehicle_id else None
        pos = cached.get(r.id)
        engine_riders.append(
            {
                "id": r.id,
                "name": u.full_name if u else r.id,
                "vehicle_type": v.vehicle_type if v else "ev_scooter",
                "lat": (pos["lat"] if pos else r.last_lat) or 12.9716,
                "lng": (pos["lng"] if pos else r.last_lng) or 77.5946,
                "on_shift": r.on_shift,
                "capacity_kg": v.capacity_kg if v else 50.0,
                "capacity_vol": v.capacity_vol if v else 1.0,
                "cold_chain": v.cold_chain if v else False,
                "base_fare_inr": v.base_fare_inr if v else None,
                "cost_per_km_inr": v.cost_per_km_inr if v else None,
                "cost_per_min_inr": v.cost_per_min_inr if v else None,
                "trust_score": r.trust_score,
                "cod_cap": r.cod_cap,
                "current_cod": r.current_cod,
                "shift_hours_limit": r.shift_hours_limit,
                "active_orders": int((rider_loads.get(r.id) or {}).get("active_orders", 0)),
                "current_load_kg": float((rider_loads.get(r.id) or {}).get("current_load_kg", 0.0)),
                "current_load_vol": float((rider_loads.get(r.id) or {}).get("current_load_vol", 0.0)),
                "hours_used": float((rider_loads.get(r.id) or {}).get("hours_used", 0.0)),
                "battery_pct": float(pos.get("battery_pct", 85.0)) if pos and pos.get("battery_pct") is not None else 85.0,
            }
        )
    return engine_orders, engine_riders


async def _apply_ai_assignments(
    db: AsyncSession,
    org_id: str,
    actor: AuthUser,
    result: dict,
    mode: str,
    ip_address: str | None,
) -> list[dict]:
    applied: list[dict] = []
    model_version = result.get("model_version")

    for s in result.get("suggestions", []):
        o = (await db.execute(select(Order).where(Order.id == s["order_id"]))).scalar_one_or_none()
        if not o or o.status != "CREATED":
            continue
        rider = (await db.execute(select(Rider).where(Rider.id == s["rider_id"]))).scalar_one_or_none()
        fastest_route = await compute_fastest_route(
            pickup_lat=o.pickup_lat,
            pickup_lng=o.pickup_lng,
            drop_lat=o.drop_lat,
            drop_lng=o.drop_lng,
            rider_lat=rider.last_lat if rider else None,
            rider_lng=rider.last_lng if rider else None,
        )
        o.assigned_rider_id = s["rider_id"]
        o.status = "ASSIGNED"
        o.assigned_route = fastest_route
        o.dispatch_queue_state = "assigned"
        s["assigned_route"] = fastest_route
        s["route_id"] = fastest_route["route_id"]
        s["route_summary"] = {
            **(s.get("route_summary") or {}),
            "distance_km": fastest_route["distance_km"],
            "eta_min": fastest_route["eta_min"],
            "source": fastest_route["source"],
            "traffic_label": fastest_route["traffic_label"],
            "includes_rider_approach": fastest_route["includes_rider_approach"],
        }

        db.add(
            Assignment(
                org_id=o.org_id,
                order_id=o.id,
                rider_id=s["rider_id"],
                assigned_by=actor.id,
                reason=f"{mode}: {s['reason']}",
            )
        )
        db.add(
            StatusEvent(
                org_id=o.org_id,
                order_id=o.id,
                from_status="CREATED",
                to_status="ASSIGNED",
                actor_id=actor.id,
                reason=s["reason"],
            )
        )
        db.add(
            DispatchDecisionLog(
                org_id=o.org_id,
                order_id=o.id,
                rider_id=s["rider_id"],
                chosen_vehicle_type=s.get("vehicle_type"),
                mode=mode,
                solver_used=s.get("solver_used") or result.get("solver"),
                model_version=model_version,
                predicted_score=s.get("predicted_score"),
                predicted_eta_min=s.get("eta_minutes"),
                confidence=s.get("confidence"),
                route_id=s.get("route_id"),
                route_summary=s.get("route_summary"),
                traffic_snapshot=s.get("traffic_snapshot"),
                weather_snapshot=s.get("weather_snapshot"),
                cost_breakdown=s.get("cost_breakdown"),
                safety_gates_fired=s.get("safety_gates_fired"),
                shadow_prediction=s.get("shadow_prediction"),
                reason=s.get("reason"),
                feature_snapshot=s.get("features"),
                rejected_riders=s.get("rejected_riders"),
                decided_by=actor.id,
            )
        )
        await write_audit_log(
            db,
            org_id=org_id,
            actor_id=actor.id,
            actor_role=actor.role,
            action=f"dispatch.{mode}",
            resource_type="order",
            resource_id=o.id,
            before_state={"status": "CREATED", "rider_id": None},
            after_state={
                "status": "ASSIGNED",
                "rider_id": s["rider_id"],
                "model_version": model_version,
                "predicted_score": s.get("predicted_score"),
            },
            ip_address=ip_address,
        )
        applied.append(s)

    for u in result.get("unassigned", []):
        db.add(
            DispatchDecisionLog(
                org_id=org_id,
                order_id=u["order_id"],
                rider_id=None,
                mode="ai_unassigned",
                solver_used=u.get("solver_used") or result.get("solver_used") or result.get("solver"),
                model_version=model_version,
                safety_gates_fired=u.get("safety_gates_fired"),
                reason=u.get("explanation"),
                rejected_riders=u.get("rejected_riders"),
                decided_by=actor.id,
            )
        )
    return applied


@router.get("/model-info")
async def get_dispatch_model_info(user: AuthUser = Depends(get_current_user)):
    require_permission(user.role, "dispatch:suggest")
    return await fetch_model_info()


@router.get("/logs")
async def list_dispatch_logs(
    mode: str | None = Query(default=None),
    order_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "dispatch:suggest")
    stmt = select(DispatchDecisionLog)
    if user.role != "super_admin":
        stmt = stmt.where(DispatchDecisionLog.org_id == user.org_id)
    if mode:
        stmt = stmt.where(DispatchDecisionLog.mode == mode)
    if order_id:
        stmt = stmt.where(DispatchDecisionLog.order_id == order_id)
    stmt = stmt.order_by(DispatchDecisionLog.created_at.desc()).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "order_id": r.order_id,
            "rider_id": r.rider_id,
            "chosen_vehicle_type": r.chosen_vehicle_type,
            "mode": r.mode,
            "solver_used": r.solver_used,
            "model_version": r.model_version,
            "predicted_score": r.predicted_score,
            "predicted_eta_min": r.predicted_eta_min,
            "confidence": r.confidence,
            "route_id": r.route_id,
            "route_summary": r.route_summary,
            "traffic_snapshot": r.traffic_snapshot,
            "weather_snapshot": r.weather_snapshot,
            "cost_breakdown": r.cost_breakdown,
            "safety_gates_fired": r.safety_gates_fired,
            "shadow_prediction": r.shadow_prediction,
            "override_reason": r.override_reason,
            "reason": r.reason,
            "feature_snapshot": r.feature_snapshot,
            "rejected_riders": r.rejected_riders,
            "decided_by": r.decided_by,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


def _matrix_points(engine_riders: list[dict], engine_orders: list[dict]) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = [(float(r["lat"]), float(r["lng"])) for r in engine_riders]
    pts += [(float(o["pickup_lat"]), float(o["pickup_lng"])) for o in engine_orders]
    pts += [(float(o["drop_lat"]), float(o["drop_lng"])) for o in engine_orders]
    return pts


@router.post("/suggest")
async def suggest_dispatch(
    payload: DispatchSuggestRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "dispatch:suggest")
    engine_orders, engine_riders = await _gather_problem(db, user.org_id, payload.order_ids)
    road_matrix = await compute_road_matrix(_matrix_points(engine_riders, engine_orders))
    result = await request_dispatch_suggestions(
        orders=engine_orders,
        riders=engine_riders,
        traffic_factor=payload.traffic_factor,
        weather_factor=payload.weather_factor,
        road_matrix=road_matrix,
    )

    org = (await db.execute(select(Organisation).where(Organisation.id == user.org_id))).scalar_one_or_none()
    should_auto = payload.auto_apply or (org and (org.auto_assign_enabled or org.dispatch_mode == "ai_auto"))
    applied: list[dict] = []
    if should_auto and result.get("suggestions"):
        applied = await _apply_ai_assignments(
            db,
            user.org_id,
            user,
            result,
            mode="ai_auto",
            ip_address=request.client.host if request.client else None,
        )

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.suggest",
        resource_type="dispatch",
        after_state={
            "solver_used": result.get("solver_used") or result.get("solver"),
            "fallback_reason": result.get("fallback_reason"),
            "model_version": result.get("model_version"),
            "order_count": len(engine_orders),
            "rider_count": len(engine_riders),
            "suggested_count": len(result.get("suggestions", [])),
            "unassigned_count": len(result.get("unassigned", [])),
            "auto_applied": len(applied),
        },
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    for s in applied:
        o = (await db.execute(select(Order).where(Order.id == s["order_id"]))).scalar_one_or_none()
        if o:
            await ws_hub.broadcast_order_event(
                o.org_id,
                o.id,
                s["rider_id"],
                o.customer_id,
                {"order_id": o.id, "status": "ASSIGNED", "rider_id": s["rider_id"], "mode": "ai_auto"},
            )
    result["auto_applied"] = len(applied)
    return result


@router.post("/auto-assign")
async def auto_assign_orders(
    payload: DispatchSuggestRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Automatically allot pending orders using the trained AI/ML model and log every decision."""
    require_permission(user.role, "dispatch:suggest")
    engine_orders, engine_riders = await _gather_problem(db, user.org_id, payload.order_ids)
    road_matrix = await compute_road_matrix(_matrix_points(engine_riders, engine_orders))
    result = await request_dispatch_suggestions(
        orders=engine_orders,
        riders=engine_riders,
        traffic_factor=payload.traffic_factor,
        weather_factor=payload.weather_factor,
        road_matrix=road_matrix,
    )
    applied = await _apply_ai_assignments(
        db,
        user.org_id,
        user,
        result,
        mode="ai_auto",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    for s in applied:
        o = (await db.execute(select(Order).where(Order.id == s["order_id"]))).scalar_one_or_none()
        if o:
            await ws_hub.broadcast_order_event(
                o.org_id,
                o.id,
                s["rider_id"],
                o.customer_id,
                {"order_id": o.id, "status": "ASSIGNED", "rider_id": s["rider_id"], "mode": "ai_auto"},
            )
    return {
        "mode": "ai_auto",
        "solver": result.get("solver"),
        "solver_used": result.get("solver_used") or result.get("solver"),
        "fallback_reason": result.get("fallback_reason"),
        "matrix_source": result.get("matrix_source"),
        "matrix_cache_hit": result.get("matrix_cache_hit"),
        "model_version": result.get("model_version"),
        "ml_loaded": result.get("ml_loaded", False),
        "assigned_count": len(applied),
        "assigned": applied,
        "unassigned": result.get("unassigned", []),
    }


@router.post("/approve")
async def approve_suggestions(
    payload: DispatchApproveRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "dispatch:suggest")
    approved = []
    for item in payload.assignments:
        order = (await db.execute(select(Order).where(Order.id == item.order_id))).scalar_one_or_none()
        rider = (await db.execute(select(Rider).where(Rider.id == item.rider_id))).scalar_one_or_none()
        if not order or not rider:
            raise HTTPException(status_code=404, detail=f"Order or rider missing for {item.order_id}")
        assert_same_org(user.role, user.org_id, order.org_id)
        assert_same_org(user.role, user.org_id, rider.org_id)
        if order.status not in ("CREATED", "ASSIGNED"):
            continue
        prev = order.status
        fastest_route = await compute_fastest_route(
            pickup_lat=order.pickup_lat,
            pickup_lng=order.pickup_lng,
            drop_lat=order.drop_lat,
            drop_lng=order.drop_lng,
            rider_lat=rider.last_lat,
            rider_lng=rider.last_lng,
        )
        order.assigned_rider_id = rider.id
        order.status = "ASSIGNED"
        order.assigned_route = fastest_route
        order.dispatch_queue_state = "assigned"
        db.add(
            Assignment(
                org_id=order.org_id,
                order_id=order.id,
                rider_id=rider.id,
                assigned_by=user.id,
                reason=item.reason or "approved AI dispatch suggestion",
            )
        )
        db.add(
            StatusEvent(
                org_id=order.org_id,
                order_id=order.id,
                from_status=prev,
                to_status="ASSIGNED",
                actor_id=user.id,
                reason=item.reason or "approved AI dispatch suggestion",
            )
        )
        db.add(
            DispatchDecisionLog(
                org_id=order.org_id,
                order_id=order.id,
                rider_id=rider.id,
                chosen_vehicle_type=item.chosen_vehicle_type,
                mode="ai_suggested_approved",
                solver_used=item.solver_used,
                model_version=item.model_version,
                predicted_score=item.predicted_score,
                predicted_eta_min=item.predicted_eta_min,
                confidence=item.confidence,
                route_id=fastest_route["route_id"],
                route_summary={
                    **(item.route_summary or {}),
                    "distance_km": fastest_route["distance_km"],
                    "eta_min": fastest_route["eta_min"],
                    "source": fastest_route["source"],
                    "traffic_label": fastest_route["traffic_label"],
                    "includes_rider_approach": fastest_route["includes_rider_approach"],
                },
                traffic_snapshot=item.traffic_snapshot,
                weather_snapshot=item.weather_snapshot,
                cost_breakdown=item.cost_breakdown,
                safety_gates_fired=item.safety_gates_fired,
                shadow_prediction=item.shadow_prediction,
                override_reason=item.override_reason,
                reason=item.reason or "approved AI dispatch suggestion",
                feature_snapshot=item.feature_snapshot,
                rejected_riders=item.rejected_riders,
                decided_by=user.id,
            )
        )
        approved.append({"order_id": order.id, "rider_id": rider.id, "assigned_route": fastest_route})

    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.approve",
        resource_type="dispatch",
        after_state={"approved": approved},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"approved_count": len(approved), "approved": approved}


@router.get("/outcomes")
async def list_assignment_outcomes(
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "dispatch:suggest")
    stmt = select(AssignmentOutcome)
    if user.role != "super_admin":
        stmt = stmt.where(AssignmentOutcome.org_id == user.org_id)
    rows = (await db.execute(stmt.order_by(AssignmentOutcome.created_at.desc()).limit(limit))).scalars().all()
    return [
        {
            "id": o.id,
            "decision_log_id": o.decision_log_id,
            "order_id": o.order_id,
            "rider_id": o.rider_id,
            "final_status": o.final_status,
            "actual_duration_min": o.actual_duration_min,
            "on_time": o.on_time,
            "failure_reason": o.failure_reason,
            "created_at": o.created_at.isoformat(),
        }
        for o in rows
    ]


@router.post("/pause")
async def pause_or_resume_auto_dispatch(
    payload: DispatchPauseRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Instantly pause or resume auto-dispatch (< 2s effective via in-memory abort flag + persisted org flag)."""
    require_permission(user.role, "orgs:settings")
    # Flip in-memory flag FIRST so any in-flight tick stops before its next write
    set_org_auto_paused(user.org_id, payload.paused)
    org = (await db.execute(select(Organisation).where(Organisation.id == user.org_id))).scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation not found")
    org.auto_assign_enabled = not payload.paused
    org.dispatch_mode = "ai_suggest" if payload.paused else "ai_auto"
    await write_audit_log(
        db,
        org_id=org.id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.pause" if payload.paused else "dispatch.resume",
        resource_type="organisation",
        resource_id=org.id,
        after_state={"paused": payload.paused, "auto_assign_enabled": org.auto_assign_enabled, "dispatch_mode": org.dispatch_mode},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "org_id": org.id,
        "paused": is_org_auto_paused(org.id),
        "auto_assign_enabled": org.auto_assign_enabled,
        "dispatch_mode": org.dispatch_mode,
    }


@router.post("/tick")
async def trigger_auto_dispatch_tick(
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run one single-leader auto-dispatch sweep on demand (expires timed-out offers & issues new ones)."""
    require_permission(user.role, "dispatch:suggest")
    return await run_auto_dispatch_tick(db, org_id=user.org_id)


@router.get("/suggest-queue")
async def list_suggest_queue(
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List CREATED orders held in the Suggest queue due to safety gates or exhausted rider offers."""
    require_permission(user.role, "dispatch:suggest")
    stmt = (
        select(Order)
        .where(Order.org_id == user.org_id, Order.status == "CREATED", Order.dispatch_queue_state == "suggest_queue")
        .order_by(Order.created_at.asc())
    )
    orders = list((await db.execute(stmt)).scalars().all())
    out = []
    for o in orders:
        last_log = (
            await db.execute(
                select(DispatchDecisionLog)
                .where(DispatchDecisionLog.order_id == o.id, DispatchDecisionLog.mode == "ai_suggest_gate")
                .order_by(DispatchDecisionLog.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        out.append(
            {
                "order_id": o.id,
                "external_ref": o.external_ref,
                "urgency": o.urgency,
                "gates": last_log.safety_gates_fired if last_log else [],
                "reason": last_log.reason if last_log else "Awaiting dispatcher review",
                "confidence": last_log.confidence if last_log else None,
                "suggested_rider_id": last_log.rider_id if last_log else None,
                "created_at": o.created_at.isoformat(),
            }
        )
    return out


@router.get("/offers")
async def list_dispatch_offers(
    status: str | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(DispatchOffer)
    if user.role == "rider":
        if not user.rider_id:
            return []
        stmt = stmt.where(DispatchOffer.org_id == user.org_id, DispatchOffer.rider_id == user.rider_id)
    else:
        require_permission(user.role, "dispatch:suggest")
        if user.role != "super_admin":
            stmt = stmt.where(DispatchOffer.org_id == user.org_id)
    if status:
        stmt = stmt.where(DispatchOffer.status == status)
    rows = (await db.execute(stmt.order_by(DispatchOffer.created_at.desc()).limit(200))).scalars().all()
    return [
        {
            "id": r.id,
            "order_id": r.order_id,
            "rider_id": r.rider_id,
            "attempt_number": r.attempt_number,
            "status": r.status,
            "reject_reason": r.reject_reason,
            "solver_used": r.solver_used,
            "model_version": r.model_version,
            "predicted_score": r.predicted_score,
            "confidence": r.confidence,
            "eta_minutes": r.eta_minutes,
            "expires_at": r.expires_at.isoformat(),
            "decided_at": r.decided_at.isoformat() if r.decided_at else None,
        }
        for r in rows
    ]


@router.post("/offers/{offer_id}/accept")
async def accept_dispatch_offer(
    offer_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    offer = (await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer_id))).scalar_one_or_none()
    if not offer:
        raise HTTPException(status_code=404, detail="Offer not found")
    assert_same_org(user.role, user.org_id, offer.org_id)
    if user.role == "rider" and offer.rider_id != user.rider_id:
        raise HTTPException(status_code=403, detail="Not your offer")
    elif user.role not in ("rider", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Forbidden")

    now = datetime.now(timezone.utc)
    if offer.status != "pending":
        raise HTTPException(status_code=409, detail=f"Offer is already '{offer.status}'")
    exp = offer.expires_at if offer.expires_at.tzinfo else offer.expires_at.replace(tzinfo=timezone.utc)
    if now > exp:
        offer.status = "expired"
        offer.decided_at = now
        await db.commit()
        raise HTTPException(status_code=409, detail="Offer window expired")

    order = (await db.execute(select(Order).where(Order.id == offer.order_id))).scalar_one_or_none()
    if not order or order.status != "CREATED":
        raise HTTPException(status_code=409, detail="Order is no longer available")
    rider = (await db.execute(select(Rider).where(Rider.id == offer.rider_id))).scalar_one_or_none()
    fastest_route = await compute_fastest_route(
        pickup_lat=order.pickup_lat,
        pickup_lng=order.pickup_lng,
        drop_lat=order.drop_lat,
        drop_lng=order.drop_lng,
        rider_lat=rider.last_lat if rider else None,
        rider_lng=rider.last_lng if rider else None,
    )

    offer.status = "accepted"
    offer.decided_at = now
    order.assigned_rider_id = offer.rider_id
    order.status = "ASSIGNED"
    order.assigned_route = fastest_route
    order.dispatch_queue_state = "assigned"

    db.add(
        Assignment(
            org_id=order.org_id,
            order_id=order.id,
            rider_id=offer.rider_id,
            assigned_by=user.id,
            reason=f"auto-dispatch offer #{offer.attempt_number} accepted",
        )
    )
    db.add(
        StatusEvent(
            org_id=order.org_id,
            order_id=order.id,
            from_status="CREATED",
            to_status="ASSIGNED",
            actor_id=user.id,
            reason=f"rider accepted offer #{offer.attempt_number}",
        )
    )
    db.add(
        DispatchDecisionLog(
            org_id=order.org_id,
            order_id=order.id,
            rider_id=offer.rider_id,
            mode="ai_auto",
            solver_used=offer.solver_used,
            model_version=offer.model_version,
            predicted_score=offer.predicted_score,
            predicted_eta_min=offer.eta_minutes,
            confidence=offer.confidence,
            route_id=fastest_route["route_id"],
            route_summary={
                "distance_km": fastest_route["distance_km"],
                "eta_min": fastest_route["eta_min"],
                "source": fastest_route["source"],
            },
            cost_breakdown=offer.cost_breakdown,
            reason=f"Rider accepted auto-dispatch offer #{offer.attempt_number}",
            decided_by=user.id,
        )
    )
    await write_audit_log(
        db,
        org_id=order.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.offer.accept",
        resource_type="dispatch_offer",
        resource_id=offer.id,
        after_state={"order_id": order.id, "rider_id": offer.rider_id, "status": "accepted"},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await ws_hub.broadcast_order_event(
        order.org_id,
        order.id,
        offer.rider_id,
        order.customer_id,
        {"order_id": order.id, "status": "ASSIGNED", "rider_id": offer.rider_id, "assigned_route": fastest_route},
    )
    return {"offer_id": offer.id, "status": "accepted", "order_id": order.id, "assigned_route": fastest_route}


@router.post("/offers/{offer_id}/reject")
async def reject_dispatch_offer(
    offer_id: str,
    payload: DispatchOfferRejectRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    offer = (await db.execute(select(DispatchOffer).where(DispatchOffer.id == offer_id))).scalar_one_or_none()
    if not offer:
        raise HTTPException(status_code=404, detail="Offer not found")
    assert_same_org(user.role, user.org_id, offer.org_id)
    if user.role == "rider" and offer.rider_id != user.rider_id:
        raise HTTPException(status_code=403, detail="Not your offer")
    elif user.role not in ("rider", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Forbidden")
    if offer.status != "pending":
        raise HTTPException(status_code=409, detail=f"Offer is already '{offer.status}'")

    now = datetime.now(timezone.utc)
    offer.status = "rejected"
    offer.decided_at = now
    offer.reject_reason = payload.reason or "rider_declined"
    order = (await db.execute(select(Order).where(Order.id == offer.order_id))).scalar_one_or_none()
    reoffer_result: dict | None = None
    if order and order.status == "CREATED":
        order.dispatch_queue_state = "auto_eligible"
        await db.flush()
        reoffer_result = await reoffer_order_now(db, offer.org_id, order)

    await write_audit_log(
        db,
        org_id=offer.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.offer.reject",
        resource_type="dispatch_offer",
        resource_id=offer.id,
        after_state={"order_id": offer.order_id, "rider_id": offer.rider_id, "reason": offer.reject_reason, "reoffer": reoffer_result},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"offer_id": offer.id, "status": "rejected", "reoffer": reoffer_result}


def _serialize_model_version(m: ModelVersion) -> dict:
    return {
        "id": m.id,
        "org_id": m.org_id,
        "version": m.version,
        "data_origin": m.data_origin,
        "status": m.status,
        "metrics": m.metrics,
        "notes": m.notes,
        "promoted_by": m.promoted_by,
        "promoted_at": m.promoted_at.isoformat() if m.promoted_at else None,
        "created_at": m.created_at.isoformat(),
    }


@router.get("/models")
async def list_model_versions(
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List registered ML model versions; auto-seeds baseline-synthetic v3.0 if empty."""
    require_permission(user.role, "dispatch:suggest")
    rows = list(
        (
            await db.execute(
                select(ModelVersion)
                .where(ModelVersion.org_id == user.org_id)
                .order_by(ModelVersion.created_at.desc())
            )
        ).scalars().all()
    )
    if not rows:
        info = await fetch_model_info()
        seed_row = ModelVersion(
            org_id=user.org_id,
            version=str(info.get("version") or "hgb-dispatch-v3.0-1m"),
            data_origin=str(info.get("data_origin") or "baseline-synthetic"),
            status="active",
            metrics=info.get("metrics"),
            notes="Auto-seeded baseline-synthetic artifact. Suitability deprecated; ETA runs in shadow mode.",
            promoted_at=datetime.now(timezone.utc),
        )
        db.add(seed_row)
        await db.commit()
        await db.refresh(seed_row)
        rows = [seed_row]
    return [_serialize_model_version(r) for r in rows]


@router.post("/models", status_code=201)
async def register_model_version(
    payload: ModelVersionCreate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orgs:settings")
    row = ModelVersion(
        org_id=user.org_id,
        version=payload.version,
        data_origin=payload.data_origin,
        status=payload.status,
        metrics=payload.metrics,
        notes=payload.notes,
        promoted_by=user.id if payload.status == "active" else None,
        promoted_at=datetime.now(timezone.utc) if payload.status == "active" else None,
    )
    db.add(row)
    await db.flush()
    await write_audit_log(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.model.register",
        resource_type="model_version",
        resource_id=row.id,
        after_state={"version": row.version, "data_origin": row.data_origin, "status": row.status},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await db.refresh(row)
    return _serialize_model_version(row)


@router.post("/models/{model_id}/promote")
async def promote_model_version(
    model_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orgs:settings")
    target = (await db.execute(select(ModelVersion).where(ModelVersion.id == model_id))).scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="Model version not found")
    assert_same_org(user.role, user.org_id, target.org_id)

    prev_active = list(
        (
            await db.execute(
                select(ModelVersion).where(
                    ModelVersion.org_id == target.org_id,
                    ModelVersion.status == "active",
                    ModelVersion.id != target.id,
                )
            )
        ).scalars().all()
    )
    for m in prev_active:
        m.status = "archived"

    before_status = target.status
    target.status = "active"
    target.promoted_by = user.id
    target.promoted_at = datetime.now(timezone.utc)
    await write_audit_log(
        db,
        org_id=target.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.model.promote",
        resource_type="model_version",
        resource_id=target.id,
        before_state={"status": before_status},
        after_state={"status": "active", "version": target.version, "archived_ids": [m.id for m in prev_active]},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await db.refresh(target)
    return _serialize_model_version(target)


@router.post("/models/{model_id}/rollback")
async def rollback_model_version(
    model_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "orgs:settings")
    target = (await db.execute(select(ModelVersion).where(ModelVersion.id == model_id))).scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="Model version not found")
    assert_same_org(user.role, user.org_id, target.org_id)

    before_status = target.status
    target.status = "rolled_back"
    fallback = (
        await db.execute(
            select(ModelVersion)
            .where(
                ModelVersion.org_id == target.org_id,
                ModelVersion.id != target.id,
                ModelVersion.status == "archived",
            )
            .order_by(ModelVersion.promoted_at.desc(), ModelVersion.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if fallback:
        fallback.status = "active"
        fallback.promoted_by = user.id
        fallback.promoted_at = datetime.now(timezone.utc)

    await write_audit_log(
        db,
        org_id=target.org_id,
        actor_id=user.id,
        actor_role=user.role,
        action="dispatch.model.rollback",
        resource_type="model_version",
        resource_id=target.id,
        before_state={"status": before_status},
        after_state={"status": "rolled_back", "restored_model_id": fallback.id if fallback else None},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    await db.refresh(target)
    return {
        "rolled_back": _serialize_model_version(target),
        "restored_active": _serialize_model_version(fallback) if fallback else None,
    }
