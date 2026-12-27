"""Auto-dispatch background loop, single-leader lock, Pause Auto switch, safety gates, and rider offer flow."""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import AsyncSessionLocal
from app.models import (
    DispatchDecisionLog,
    DispatchOffer,
    Notification,
    Order,
    Organisation,
    Rider,
    User,
    Vehicle,
)
from app.services.dispatch_client import request_dispatch_suggestions
from app.services.redis_store import location_cache
from app.services.routing_service import compute_road_matrix
from app.state_machine import ACTIVE_TRACKING_STATUSES
from app.ws import ws_hub

logger = logging.getLogger("dispatchlive.autodispatch")

# Fast in-process pause flag checked before every single offer write so Pause Auto stops
# new automatic assignments immediately (< 2 s, typically < 10 ms).
_PAUSED_ORGS: set[str] = set()
_PROCESS_LOCK = asyncio.Lock()
_LOOP_TASK: asyncio.Task | None = None
_STOP_EVENT = asyncio.Event()


def set_org_auto_paused(org_id: str, paused: bool) -> None:
    if paused:
        _PAUSED_ORGS.add(org_id)
    else:
        _PAUSED_ORGS.discard(org_id)


def is_org_auto_paused(org_id: str) -> bool:
    return org_id in _PAUSED_ORGS


def reset_pause_state() -> None:
    _PAUSED_ORGS.clear()


async def _acquire_leader_lock(ttl_ms: int = 25000) -> str | None:
    """Ensure only one process/replica runs auto-dispatch decisions at a time."""
    token = str(uuid.uuid4())
    r = location_cache._redis
    if r is not None:
        try:
            ok = await r.set("dispatchlive:auto_dispatch_leader", token, nx=True, px=ttl_ms)
            return token if ok else None
        except Exception:
            pass
    if _PROCESS_LOCK.locked():
        return None
    await _PROCESS_LOCK.acquire()
    return f"local:{token}"


async def _release_leader_lock(token: str | None) -> None:
    if not token:
        return
    if token.startswith("local:"):
        if _PROCESS_LOCK.locked():
            _PROCESS_LOCK.release()
        return
    r = location_cache._redis
    if r is not None:
        try:
            cur = await r.get("dispatchlive:auto_dispatch_leader")
            if cur == token:
                await r.delete("dispatchlive:auto_dispatch_leader")
        except Exception:
            pass


def evaluate_safety_gates(
    suggestion: dict[str, Any],
    order: Order,
    ml_loaded: bool,
    solver_used: str | None,
    now: datetime,
    confidence_threshold: float,
    min_deadline_margin_min: float,
) -> list[str]:
    """Return safety-gate reasons that must push an order to the Suggest queue."""
    gates: list[str] = []
    if not ml_loaded:
        gates.append("model_unavailable")
    if solver_used and solver_used.startswith("greedy-fallback-"):
        gates.append("solver_fallback_used")
    conf = suggestion.get("confidence")
    if conf is None or float(conf) < confidence_threshold:
        gates.append(f"low_confidence:{conf}")
    if order.sla_due_at is not None:
        sla_due = order.sla_due_at
        if sla_due.tzinfo is None:
            sla_due = sla_due.replace(tzinfo=timezone.utc)
        remaining_min = (sla_due - now).total_seconds() / 60.0
        eta_min = float(suggestion.get("eta_minutes") or 0.0)
        margin = remaining_min - eta_min
        if margin < min_deadline_margin_min:
            gates.append(f"low_deadline_margin:{margin:.1f}m")
    return gates


async def _alert_dispatchers(db: AsyncSession, org_id: str, order: Order, event_type: str, message: str, payload: dict[str, Any]) -> None:
    db.add(
        Notification(
            org_id=org_id,
            user_id=None,
            channel="in_app",
            event_type=event_type,
            destination_masked="dispatchers",
            payload={"order_id": order.id, "external_ref": order.external_ref, "message": message, **payload},
            status="queued",
        )
    )
    await ws_hub.broadcast_to_org_admins(
        org_id,
        {"type": event_type, "order_id": order.id, "external_ref": order.external_ref, "message": message, **payload},
    )


async def compute_active_rider_loads(db: AsyncSession, org_id: str) -> dict[str, dict[str, float]]:
    """Compute real ongoing active_orders, load_kg, load_vol, and hours_used per rider from active orders."""
    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    active_load_statuses = tuple(ACTIVE_TRACKING_STATUSES) + ("ASSIGNED",)
    rows = (
        await db.execute(
            select(
                Order.assigned_rider_id,
                Order.weight_kg,
                Order.volume_m3,
                Order.created_at,
                Order.updated_at,
            ).where(Order.org_id == org_id, Order.status.in_(active_load_statuses))
        )
    ).all()

    stats: dict[str, dict[str, Any]] = {}
    for rid, w_kg, vol_m3, created_at, _updated_at in rows:
        if not rid:
            continue
        st = stats.setdefault(rid, {"active_orders": 0, "current_load_kg": 0.0, "current_load_vol": 0.0, "earliest_at": None})
        st["active_orders"] += 1
        st["current_load_kg"] += float(w_kg or 0.0)
        st["current_load_vol"] += float(vol_m3 or 0.0)
        if created_at is not None:
            cat = created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc)
            if cat >= day_start and (st["earliest_at"] is None or cat < st["earliest_at"]):
                st["earliest_at"] = cat

    # Prefer exact rider.shift_started_at when present; fall back to earliest active order today
    rider_rows = (
        await db.execute(select(Rider.id, Rider.shift_started_at, Rider.on_shift).where(Rider.org_id == org_id))
    ).all()
    shift_starts: dict[str, datetime] = {}
    for rid, started_at, on_shift in rider_rows:
        if on_shift and started_at is not None:
            sat = started_at if started_at.tzinfo else started_at.replace(tzinfo=timezone.utc)
            shift_starts[rid] = sat

    out: dict[str, dict[str, float]] = {}
    all_rids = set(stats.keys()) | set(shift_starts.keys())
    for rid in all_rids:
        st = stats.get(rid, {"active_orders": 0, "current_load_kg": 0.0, "current_load_vol": 0.0, "earliest_at": None})
        hours = 0.0
        if rid in shift_starts:
            hours = max(0.0, (now - shift_starts[rid]).total_seconds() / 3600.0)
        elif st["earliest_at"] is not None:
            hours = max(0.0, (now - st["earliest_at"]).total_seconds() / 3600.0)
        out[rid] = {
            "active_orders": int(st["active_orders"]),
            "current_load_kg": round(st["current_load_kg"], 2),
            "current_load_vol": round(st["current_load_vol"], 3),
            "hours_used": round(hours, 2),
        }
    return out


async def _gather_org_problem(
    db: AsyncSession,
    org_id: str,
    orders: list[Order],
    exclude_rider_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    riders = list((await db.execute(select(Rider).where(Rider.org_id == org_id, Rider.on_shift == True))).scalars().all())  # noqa: E712
    if exclude_rider_ids:
        riders = [r for r in riders if r.id not in exclude_rider_ids]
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
    engine_riders: list[dict[str, Any]] = []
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
            }
        )
    return engine_orders, engine_riders


async def _offer_single_order(
    db: AsyncSession,
    org_id: str,
    order: Order,
    now: datetime,
) -> dict[str, Any]:
    """Run solver for a single order excluding riders who previously rejected/expired, and apply safety gates."""
    settings = get_settings()
    if is_org_auto_paused(org_id):
        return {"order_id": order.id, "outcome": "paused"}

    prev_offers = list(
        (await db.execute(select(DispatchOffer).where(DispatchOffer.order_id == order.id))).scalars().all()
    )
    excluded_riders = {o.rider_id for o in prev_offers if o.status in ("rejected", "expired", "pending")}
    attempt = len(prev_offers) + 1

    if attempt > settings.auto_dispatch_max_offer_attempts:
        order.dispatch_queue_state = "suggest_queue"
        db.add(
            DispatchDecisionLog(
                org_id=org_id,
                order_id=order.id,
                rider_id=None,
                mode="ai_suggest_gate",
                safety_gates_fired=["max_offer_attempts_exhausted"],
                reason=f"All {settings.auto_dispatch_max_offer_attempts} rider offers rejected/expired — escalated to dispatcher",
                rejected_riders=[{"rider_id": rid, "reasons": ["rejected_or_timed_out"]} for rid in sorted(excluded_riders)],
            )
        )
        await _alert_dispatchers(
            db,
            org_id,
            order,
            "dispatch.offer_exhausted",
            f"Order {order.external_ref}: all {settings.auto_dispatch_max_offer_attempts} rider offers declined/expired. Needs dispatcher action.",
            {"attempts": len(prev_offers)},
        )
        return {"order_id": order.id, "outcome": "exhausted"}

    engine_orders, engine_riders = await _gather_org_problem(db, org_id, [order], exclude_rider_ids=excluded_riders)
    if not engine_riders:
        order.dispatch_queue_state = "suggest_queue"
        db.add(
            DispatchDecisionLog(
                org_id=org_id,
                order_id=order.id,
                rider_id=None,
                mode="ai_suggest_gate",
                safety_gates_fired=["no_remaining_riders"],
                reason="No remaining eligible riders after prior rejections/timeouts",
            )
        )
        await _alert_dispatchers(
            db,
            org_id,
            order,
            "dispatch.offer_exhausted",
            f"Order {order.external_ref}: no remaining riders available after rejections/timeouts.",
            {"attempts": len(prev_offers)},
        )
        return {"order_id": order.id, "outcome": "no_riders"}

    pts = [(float(r["lat"]), float(r["lng"])) for r in engine_riders] + [
        (order.pickup_lat, order.pickup_lng),
        (order.drop_lat, order.drop_lng),
    ]
    road_matrix = await compute_road_matrix(pts)
    result = await request_dispatch_suggestions(engine_orders, engine_riders, road_matrix=road_matrix)

    # Re-check Pause Auto right after solver I/O so pause stops new offers immediately
    if is_org_auto_paused(org_id):
        return {"order_id": order.id, "outcome": "paused"}
    org_fresh = (await db.execute(select(Organisation).where(Organisation.id == org_id))).scalar_one_or_none()
    if not org_fresh or not org_fresh.auto_assign_enabled or org_fresh.dispatch_mode != "ai_auto":
        return {"order_id": order.id, "outcome": "paused"}

    sugg_list = result.get("suggestions", [])
    if not sugg_list:
        order.dispatch_queue_state = "suggest_queue"
        u = (result.get("unassigned") or [{}])[0]
        gates = u.get("safety_gates_fired") or ["no_eligible_rider"]
        db.add(
            DispatchDecisionLog(
                org_id=org_id,
                order_id=order.id,
                rider_id=None,
                mode="ai_suggest_gate",
                solver_used=result.get("solver_used") or result.get("solver"),
                model_version=result.get("model_version"),
                safety_gates_fired=gates,
                reason=u.get("explanation") or "No eligible rider found — moved to Suggest queue",
                rejected_riders=u.get("rejected_riders"),
            )
        )
        await _alert_dispatchers(
            db,
            org_id,
            order,
            "dispatch.suggest_queue",
            f"Order {order.external_ref} pushed to Suggest queue: {', '.join(gates)}",
            {"gates": gates},
        )
        return {"order_id": order.id, "outcome": "suggest_queue", "gates": gates}

    sugg = sugg_list[0]
    gates = evaluate_safety_gates(
        sugg,
        order,
        ml_loaded=bool(result.get("ml_loaded", False)),
        solver_used=sugg.get("solver_used") or result.get("solver_used"),
        now=now,
        confidence_threshold=settings.auto_dispatch_confidence_threshold,
        min_deadline_margin_min=settings.auto_dispatch_min_deadline_margin_min,
    )
    if gates:
        order.dispatch_queue_state = "suggest_queue"
        db.add(
            DispatchDecisionLog(
                org_id=org_id,
                order_id=order.id,
                rider_id=sugg["rider_id"],
                chosen_vehicle_type=sugg.get("vehicle_type"),
                mode="ai_suggest_gate",
                solver_used=sugg.get("solver_used") or result.get("solver_used"),
                model_version=result.get("model_version"),
                predicted_score=sugg.get("predicted_score"),
                predicted_eta_min=sugg.get("eta_minutes"),
                confidence=sugg.get("confidence"),
                cost_breakdown=sugg.get("cost_breakdown"),
                safety_gates_fired=gates,
                reason=f"Safety gate pushed order to Suggest queue: {', '.join(gates)}",
                rejected_riders=sugg.get("rejected_riders"),
            )
        )
        await _alert_dispatchers(
            db,
            org_id,
            order,
            "dispatch.suggest_queue",
            f"Order {order.external_ref} held in Suggest queue ({', '.join(gates)})",
            {"gates": gates},
        )
        return {"order_id": order.id, "outcome": "suggest_queue", "gates": gates}

    # All gates passed — issue a time-bound rider offer
    expires_at = now + timedelta(seconds=settings.auto_dispatch_offer_window_seconds)
    offer = DispatchOffer(
        org_id=org_id,
        order_id=order.id,
        rider_id=sugg["rider_id"],
        attempt_number=attempt,
        status="pending",
        solver_used=sugg.get("solver_used") or result.get("solver_used"),
        model_version=result.get("model_version"),
        predicted_score=sugg.get("predicted_score"),
        confidence=sugg.get("confidence"),
        eta_minutes=sugg.get("eta_minutes"),
        cost_breakdown=sugg.get("cost_breakdown"),
        expires_at=expires_at,
    )
    db.add(offer)
    order.dispatch_queue_state = "offer_pending"
    await db.flush()

    rider = (await db.execute(select(Rider).where(Rider.id == sugg["rider_id"]))).scalar_one_or_none()
    if rider:
        db.add(
            Notification(
                org_id=org_id,
                user_id=rider.user_id,
                channel="in_app",
                event_type="dispatch.offer",
                destination_masked=f"rider:{rider.id[:6]}",
                payload={
                    "offer_id": offer.id,
                    "order_id": order.id,
                    "external_ref": order.external_ref,
                    "expires_at": expires_at.isoformat(),
                    "eta_minutes": sugg.get("eta_minutes"),
                    "attempt_number": attempt,
                },
                status="queued",
            )
        )
    await ws_hub.broadcast_to_org_admins(
        org_id,
        {
            "type": "dispatch.offer_created",
            "offer_id": offer.id,
            "order_id": order.id,
            "rider_id": sugg["rider_id"],
            "attempt_number": attempt,
            "expires_at": expires_at.isoformat(),
        },
    )
    return {
        "order_id": order.id,
        "outcome": "offered",
        "offer_id": offer.id,
        "rider_id": sugg["rider_id"],
        "attempt_number": attempt,
        "expires_at": expires_at.isoformat(),
    }


async def run_auto_dispatch_tick(
    db: AsyncSession,
    org_id: str | None = None,
    only_order_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run one single-leader sweep: expire timed-out offers, re-offer, and dispatch eligible CREATED orders."""
    now = now or datetime.now(timezone.utc)
    lock_token = await _acquire_leader_lock()
    if lock_token is None:
        return {"skipped": True, "reason": "leader_lock_held", "results": []}

    results: list[dict[str, Any]] = []
    expired_count = 0
    try:
        org_stmt = select(Organisation).where(Organisation.auto_assign_enabled == True, Organisation.dispatch_mode == "ai_auto")  # noqa: E712
        if org_id:
            org_stmt = org_stmt.where(Organisation.id == org_id)
        orgs = list((await db.execute(org_stmt)).scalars().all())

        for org in orgs:
            if is_org_auto_paused(org.id):
                results.append({"org_id": org.id, "outcome": "paused"})
                continue

            # 1. Expire pending offers whose accept window has elapsed, then immediately re-offer
            exp_stmt = select(DispatchOffer).where(
                DispatchOffer.org_id == org.id,
                DispatchOffer.status == "pending",
                DispatchOffer.expires_at <= now,
            )
            expired_offers = list((await db.execute(exp_stmt)).scalars().all())
            orders_to_reoffer: list[Order] = []
            for off in expired_offers:
                off.status = "expired"
                off.decided_at = now
                off.reject_reason = "offer_window_timeout"
                expired_count += 1
                ord_obj = (await db.execute(select(Order).where(Order.id == off.order_id))).scalar_one_or_none()
                if ord_obj and ord_obj.status == "CREATED":
                    ord_obj.dispatch_queue_state = "auto_eligible"
                    orders_to_reoffer.append(ord_obj)
            await db.flush()

            for ord_obj in orders_to_reoffer:
                if is_org_auto_paused(org.id):
                    break
                res = await _offer_single_order(db, org.id, ord_obj, now)
                results.append(res)

            # 2. Dispatch eligible pending CREATED orders (instant first)
            ord_stmt = select(Order).where(
                Order.org_id == org.id,
                Order.status == "CREATED",
                Order.dispatch_queue_state == "auto_eligible",
            )
            if only_order_id:
                ord_stmt = ord_stmt.where(Order.id == only_order_id)
            pending_orders = list((await db.execute(ord_stmt)).scalars().all())
            pending_orders.sort(key=lambda o: (0 if str(o.urgency).lower() == "instant" else 1, o.created_at))

            for ord_obj in pending_orders:
                if is_org_auto_paused(org.id):
                    results.append({"order_id": ord_obj.id, "outcome": "paused"})
                    break
                if any(r.get("order_id") == ord_obj.id for r in results):
                    continue
                res = await _offer_single_order(db, org.id, ord_obj, now)
                results.append(res)

        await db.commit()
        return {"skipped": False, "expired_count": expired_count, "results": results}
    finally:
        await _release_leader_lock(lock_token)


async def reoffer_order_now(db: AsyncSession, org_id: str, order: Order) -> dict[str, Any]:
    """Immediately re-run solver for one order after a rider rejects an offer (under leader lock)."""
    lock_token = await _acquire_leader_lock()
    if lock_token is None:
        return {"order_id": order.id, "outcome": "deferred_lock_held"}
    try:
        return await _offer_single_order(db, org_id, order, datetime.now(timezone.utc))
    finally:
        await _release_leader_lock(lock_token)


def schedule_instant_dispatch(org_id: str, order_id: str) -> None:
    """Kick off immediate auto-dispatch for an `instant` urgency order without blocking the HTTP response."""
    if is_org_auto_paused(org_id):
        return

    async def _runner() -> None:
        try:
            async with AsyncSessionLocal() as db:
                await run_auto_dispatch_tick(db, org_id=org_id, only_order_id=order_id)
        except Exception as exc:
            logger.warning("Instant auto-dispatch failed for %s: %s", order_id, exc)

    try:
        asyncio.get_running_loop().create_task(_runner())
    except RuntimeError:
        pass


async def _batch_loop() -> None:
    settings = get_settings()
    interval = max(1, min(30, int(settings.auto_dispatch_interval_seconds)))
    while not _STOP_EVENT.is_set():
        try:
            async with AsyncSessionLocal() as db:
                await run_auto_dispatch_tick(db)
        except Exception as exc:
            logger.warning("Auto-dispatch batch tick error: %s", exc)
        try:
            await asyncio.wait_for(_STOP_EVENT.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


def start_auto_dispatch_loop() -> None:
    global _LOOP_TASK
    settings = get_settings()
    if not settings.auto_dispatch_enabled or (_LOOP_TASK and not _LOOP_TASK.done()):
        return
    _STOP_EVENT.clear()
    _LOOP_TASK = asyncio.create_task(_batch_loop())
    logger.info("Auto-dispatch loop started (interval=%ss)", settings.auto_dispatch_interval_seconds)


async def stop_auto_dispatch_loop() -> None:
    global _LOOP_TASK
    _STOP_EVENT.set()
    if _LOOP_TASK and not _LOOP_TASK.done():
        _LOOP_TASK.cancel()
        try:
            await _LOOP_TASK
        except asyncio.CancelledError:
            pass
    _LOOP_TASK = None
