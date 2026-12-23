from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.db import get_db
from app.models import Assignment, AssignmentOutcome, DispatchDecisionLog, Order, Organisation, Rider, StatusEvent, User, Vehicle
from app.rbac import assert_same_org, require_permission
from app.schemas import DispatchApproveRequest, DispatchSuggestRequest
from app.services.audit import write_audit_log
from app.services.dispatch_client import fetch_model_info, request_dispatch_suggestions
from app.services.redis_store import location_cache
from app.services.routing_service import compute_fastest_route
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

    active_counts_res = await db.execute(
        select(Order.assigned_rider_id, func.count(Order.id))
        .where(Order.org_id == org_id, Order.status.in_(ACTIVE_TRACKING_STATUSES))
        .group_by(Order.assigned_rider_id)
    )
    active_counts = {row[0]: int(row[1]) for row in active_counts_res.all() if row[0]}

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
                "active_orders": active_counts.get(r.id, 0),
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
                model_version=model_version,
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
            "override_reason": r.override_reason,
            "reason": r.reason,
            "feature_snapshot": r.feature_snapshot,
            "rejected_riders": r.rejected_riders,
            "decided_by": r.decided_by,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/suggest")
async def suggest_dispatch(
    payload: DispatchSuggestRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    require_permission(user.role, "dispatch:suggest")
    engine_orders, engine_riders = await _gather_problem(db, user.org_id, payload.order_ids)
    result = await request_dispatch_suggestions(
        orders=engine_orders,
        riders=engine_riders,
        traffic_factor=payload.traffic_factor,
        weather_factor=payload.weather_factor,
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
    result = await request_dispatch_suggestions(
        orders=engine_orders,
        riders=engine_riders,
        traffic_factor=payload.traffic_factor,
        weather_factor=payload.weather_factor,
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
