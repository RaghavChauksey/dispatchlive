"""Pickup-and-delivery dispatch engine: OR-Tools primary solver + labelled greedy fallback.

All hard constraints and operating costs come from dispatch/eligibility.py (single source of truth).
ML predictions enrich scoring/ETA features and break ties; OR-Tools makes the primary routing
and assignment decision whenever available. Greedy only runs as an explicitly labelled fallback.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from eligibility import check_eligibility, compute_trip_cost_breakdown, scale_travel_time_for_vehicle
from ortools_solver import HAS_ORTOOLS, ORTOOLS_SOLVER_NAME, _valid_road_matrix, solve_pickup_delivery_ortools

MODEL_DIR = Path(__file__).resolve().parent / "model"
MODEL_PATH = MODEL_DIR / "rider_ranker.joblib"
META_PATH = MODEL_DIR / "model_meta.json"

URGENCY_LEVEL = {"low": 0, "normal": 1, "high": 2, "urgent": 3, "critical": 4}

_MODEL_ARTIFACT: dict[str, Any] | None = None
_MODEL_META: dict[str, Any] | None = None


def _load_model() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    global _MODEL_ARTIFACT, _MODEL_META
    if _MODEL_ARTIFACT is None and MODEL_PATH.exists():
        try:
            _MODEL_ARTIFACT = joblib.load(MODEL_PATH)
        except Exception:
            _MODEL_ARTIFACT = None
    if _MODEL_META is None and META_PATH.exists():
        try:
            _MODEL_META = json.loads(META_PATH.read_text(encoding="utf-8"))
        except Exception:
            _MODEL_META = {}
    return _MODEL_ARTIFACT, _MODEL_META or {}


def reload_model() -> None:
    global _MODEL_ARTIFACT, _MODEL_META
    _MODEL_ARTIFACT = None
    _MODEL_META = None


def get_model_info() -> dict[str, Any]:
    artifact, meta = _load_model()
    base = dict(meta) if (artifact and meta) else {
        "version": "heuristic-fallback-v1",
        "algorithm": "Deterministic weighted constraint heuristic",
    }
    base["loaded"] = artifact is not None
    base["data_origin"] = base.get("data_origin", "baseline-synthetic")
    base["suitability_deprecated"] = True
    base["ortools_available"] = HAS_ORTOOLS
    base["primary_solver"] = ORTOOLS_SOLVER_NAME if HAS_ORTOOLS else f"greedy-fallback-{base['version']}"
    base["warning"] = "baseline-synthetic: Synthetic training metrics validate the pipeline only — NOT real-world accuracy."
    return base


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _vehicle_match_score(rider: dict[str, Any], order: dict[str, Any]) -> float:
    vtype = str(rider.get("vehicle_type", "")).lower()
    if order.get("is_bulky") and vtype in ("tempo", "tata_ace", "mini_truck", "van", "refrigerated_van"):
        return 1.0
    if order.get("temp_control") and rider.get("cold_chain"):
        return 1.0
    if order.get("narrow_lane") and vtype in ("bicycle", "ev_scooter", "cargo_bike", "bike", "motorbike"):
        return 1.0
    weight = float(order.get("weight_kg", 1.0))
    if weight <= 5 and vtype in ("ev_scooter", "bicycle", "bike", "cargo_bike", "motorbike"):
        return 1.0
    if weight > 25 and float(rider.get("capacity_kg", 50.0)) >= 80:
        return 1.0
    return 0.8


def _predict_pair(feature_map: dict[str, float], artifact: dict[str, Any] | None) -> tuple[float, float]:
    if artifact is not None and all(name in feature_map for name in artifact["features"]):
        ordered = [feature_map[name] for name in artifact["features"]]
        arr = np.array([ordered], dtype=float)
        score = float(np.clip(artifact["score_model"].predict(arr)[0], 0.0, 100.0))
        eta = float(np.clip(artifact["eta_model"].predict(arr)[0], 5.0, 180.0))
        return round(score, 2), round(eta, 1)

    base_speed = max(8.0, 28.0 / (feature_map["traffic_factor"] * feature_map["weather_factor"]))
    eta = ((feature_map["dist_to_pickup_km"] + feature_map["pickup_to_drop_km"]) / base_speed) * 60.0 + 5.0 + feature_map["rider_active_load"] * 4.0
    score = max(
        0.0,
        min(
            100.0,
            84.0
            - feature_map["dist_to_pickup_km"] * 2.8
            - feature_map["rider_active_load"] * 6.0
            - (feature_map.get("estimated_cost_inr", 50.0) / 25.0) * 1.9
            + (feature_map["rider_trust_score"] - 0.75) * 30.0
            + (feature_map["vehicle_type_match"] - 0.75) * 24.0,
        ),
    )
    return round(score, 2), round(eta, 1)


def _evaluate_candidate(
    rider: dict[str, Any],
    order: dict[str, Any],
    lat: float,
    lng: float,
    load_kg: float,
    load_vol: float,
    current_cod: float,
    hours_used: float,
    assigned_count: int,
    traffic_factor: float,
    weather_factor: float,
    avg_speed_kmh: float,
    artifact: dict[str, Any] | None,
    road_dist_to_pickup_km: float | None = None,
    road_pickup_to_drop_km: float | None = None,
    road_base_min_to_pickup: float | None = None,
    road_base_min_pickup_to_drop: float | None = None,
    includes_live_traffic: bool = False,
) -> tuple[dict[str, Any] | None, list[str]]:
    dist_to_pickup = road_dist_to_pickup_km if road_dist_to_pickup_km is not None else haversine_km(lat, lng, float(order["pickup_lat"]), float(order["pickup_lng"]))
    pickup_to_drop = road_pickup_to_drop_km if road_pickup_to_drop_km is not None else haversine_km(float(order["pickup_lat"]), float(order["pickup_lng"]), float(order["drop_lat"]), float(order["drop_lng"]))
    total_km = dist_to_pickup + pickup_to_drop
    vtype = str(rider.get("vehicle_type", "ev_scooter"))

    if road_base_min_to_pickup is not None and road_base_min_pickup_to_drop is not None:
        base_min = road_base_min_to_pickup + road_base_min_pickup_to_drop
    else:
        base_min = (total_km / 28.0) * 60.0
    scaled_eta_min = scale_travel_time_for_vehicle(
        base_min,
        vtype,
        traffic_factor=traffic_factor,
        weather_factor=weather_factor,
        includes_live_traffic=includes_live_traffic,
    )
    trip_hours = (scaled_eta_min / 60.0) + 0.12

    rider_snapshot = {**rider, "current_cod": current_cod}
    violations = check_eligibility(rider_snapshot, order, load_kg, load_vol, hours_used, trip_hours)
    if violations:
        return None, violations

    rough_eta = scaled_eta_min + 5.0
    cost_bd = compute_trip_cost_breakdown(
        rider.get("vehicle_type", "ev_scooter"),
        total_km,
        rough_eta,
        batched_orders=1,
        urgency=str(order.get("urgency", "normal")),
        cost_override=rider,
    )
    cod_cap = max(1.0, float(rider.get("cod_cap", 10000.0)))
    shift_lim = max(0.5, float(rider.get("shift_hours_limit", 8.0)))
    features = {
        "dist_to_pickup_km": round(dist_to_pickup, 3),
        "pickup_to_drop_km": round(pickup_to_drop, 3),
        "traffic_factor": traffic_factor,
        "weather_factor": weather_factor,
        "urgency_level": float(URGENCY_LEVEL.get(str(order.get("urgency", "normal")).lower(), 1)),
        "is_fragile": 1.0 if order.get("fragile") else 0.0,
        "needs_cold_chain": 1.0 if order.get("temp_control") else 0.0,
        "is_bulky": 1.0 if order.get("is_bulky") else 0.0,
        "narrow_lane": 1.0 if order.get("narrow_lane") else 0.0,
        "rider_trust_score": float(rider.get("trust_score", 0.85)),
        "rider_active_load": float(assigned_count),
        "cod_utilization": min(1.0, (current_cod + float(order.get("cod_amount", 0.0))) / cod_cap),
        "shift_remaining_pct": max(0.05, (shift_lim - hours_used) / shift_lim),
        "vehicle_type_match": _vehicle_match_score(rider, order),
        "estimated_cost_inr": float(cost_bd["total_inr"]),
    }
    ml_score, pred_eta = _predict_pair(features, artifact)
    return {
        "rider_id": rider["id"],
        "rider_name": rider.get("name", rider["id"]),
        "vehicle_type": rider.get("vehicle_type", "ev_scooter"),
        "distance_km": round(total_km, 2),
        "pickup_distance_km": round(dist_to_pickup, 2),
        "eta_minutes": max(5, int(round(pred_eta))),
        "predicted_score": ml_score,
        "cost_breakdown": cost_bd,
        "trip_hours": trip_hours,
        "features": features,
    }, []


def solve_dispatch(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
    force_greedy: bool = False,
    road_matrix: dict[str, Any] | None = None,
    use_ml_eta_in_solver: bool = False,
) -> dict[str, Any]:
    """Solve order dispatch with OR-Tools as primary path and greedy only as labelled fallback.

    ML ETA predictions run in shadow mode by default (`use_ml_eta_in_solver=False`) so
    baseline-synthetic models never silently control production decisions. When
    `use_ml_eta_in_solver=True`, ML-predicted ETAs replace duration entries in a copy of
    the solver road matrix (used for Step 5/6 replay & promoted real-data models).
    Synthetic suitability score is deprecated and is NOT used to pick riders.
    """
    artifact, _meta = _load_model()
    model_version = artifact["version"] if artifact else "heuristic-fallback-v1"
    traffic_factor = max(0.5, float(traffic_factor))
    weather_factor = max(0.5, float(weather_factor))
    avg_speed_kmh = max(8.0, 28.0 / (traffic_factor * weather_factor))
    now_iso = datetime.now(timezone.utc).isoformat()

    expected_n = len(riders) + 2 * len(orders)
    use_matrix = _valid_road_matrix(road_matrix, expected_n)
    matrix_source = str(road_matrix.get("source", "road-matrix")) if use_matrix and road_matrix else "haversine-fallback"
    matrix_live_traffic = bool(road_matrix.get("includes_live_traffic", False)) if use_matrix and road_matrix else False
    matrix_cache_hit = bool(road_matrix.get("cache_hit", False)) if use_matrix and road_matrix else False
    if use_matrix and road_matrix and matrix_live_traffic and traffic_factor <= 1.0:
        traffic_factor = max(1.0, float(road_matrix.get("avg_traffic_ratio", 1.0)))

    rider_idx_map = {r["id"]: i for i, r in enumerate(riders)}
    order_idx_map = {o["id"]: i for i, o in enumerate(orders)}

    traffic_snapshot = {
        "ratio": traffic_factor,
        "source": matrix_source,
        "includes_live_traffic": matrix_live_traffic,
        "matrix_cache_hit": matrix_cache_hit,
        "recorded_at": now_iso,
    }
    weather_snapshot = {"factor": weather_factor, "source": "open_meteo_or_default", "recorded_at": now_iso}

    if not orders:
        return {
            "solver": "no-pending-orders",
            "solver_used": "no-pending-orders",
            "fallback_reason": None,
            "matrix_source": "empty",
            "matrix_cache_hit": False,
            "includes_live_traffic": False,
            "ortools_available": HAS_ORTOOLS,
            "routes": {},
            "model_version": model_version,
            "ml_loaded": artifact is not None,
            "traffic_factor": traffic_factor,
            "weather_factor": weather_factor,
            "suggestions": [],
            "unassigned": [],
        }

    solver_matrix = road_matrix if use_matrix else None
    if use_ml_eta_in_solver and artifact is not None and orders and riders:
        # Build a matrix copy where ML-predicted ETAs feed OR-Tools arc costs
        n_r = len(riders)
        n_o = len(orders)
        n_total = n_r + 2 * n_o
        base_d = [
            [float(road_matrix["distances_km"][i][j]) if (use_matrix and road_matrix) else 0.0 for j in range(n_total)]
            for i in range(n_total)
        ]
        base_t = [
            [float(road_matrix["durations_min"][i][j]) if (use_matrix and road_matrix) else 0.0 for j in range(n_total)]
            for i in range(n_total)
        ]
        for ri, r in enumerate(riders):
            for oi, o in enumerate(orders):
                p_idx = n_r + oi
                d_idx = n_r + n_o + oi
                d_p = base_d[ri][p_idx] if use_matrix else haversine_km(float(r["lat"]), float(r["lng"]), float(o["pickup_lat"]), float(o["pickup_lng"]))
                d_d = base_d[p_idx][d_idx] if use_matrix else haversine_km(float(o["pickup_lat"]), float(o["pickup_lng"]), float(o["drop_lat"]), float(o["drop_lng"]))
                if not use_matrix:
                    base_d[ri][p_idx] = base_d[p_idx][ri] = d_p
                    base_d[p_idx][d_idx] = base_d[d_idx][p_idx] = d_d
                    base_t[ri][p_idx] = base_t[p_idx][ri] = (d_p / 28.0) * 60.0
                    base_t[p_idx][d_idx] = base_t[d_idx][p_idx] = (d_d / 28.0) * 60.0
                f_map = {
                    "dist_to_pickup_km": d_p,
                    "pickup_to_drop_km": d_d,
                    "traffic_factor": traffic_factor,
                    "weather_factor": weather_factor,
                    "urgency_level": float(URGENCY_LEVEL.get(str(o.get("urgency", "normal")).lower(), 1)),
                    "is_fragile": 1.0 if o.get("fragile") else 0.0,
                    "needs_cold_chain": 1.0 if o.get("temp_control") else 0.0,
                    "is_bulky": 1.0 if o.get("is_bulky") else 0.0,
                    "narrow_lane": 1.0 if o.get("narrow_lane") else 0.0,
                    "rider_trust_score": float(r.get("trust_score", 0.85)),
                    "rider_active_load": float(r.get("active_orders", 0)),
                    "cod_utilization": min(1.0, (float(r.get("current_cod", 0.0)) + float(o.get("cod_amount", 0.0))) / max(1.0, float(r.get("cod_cap", 10000.0)))),
                    "shift_remaining_pct": max(0.05, (max(0.5, float(r.get("shift_hours_limit", 8.0))) - float(r.get("hours_used", 0.0))) / max(0.5, float(r.get("shift_hours_limit", 8.0)))),
                    "vehicle_type_match": _vehicle_match_score(r, o),
                    "estimated_cost_inr": float(compute_trip_cost_breakdown(r.get("vehicle_type", "ev_scooter"), d_p + d_d, ((d_p + d_d) / 28.0) * 60.0, urgency=str(o.get("urgency", "normal")), cost_override=r)["total_inr"]),
                }
                _s, ml_eta = _predict_pair(f_map, artifact)
                total_d = max(0.05, d_p + d_d)
                base_t[ri][p_idx] = round(ml_eta * (d_p / total_d), 2)
                base_t[p_idx][d_idx] = round(ml_eta * (d_d / total_d), 2)
        solver_matrix = {
            "source": f"{matrix_source}+ml-eta",
            "includes_live_traffic": matrix_live_traffic,
            "avg_traffic_ratio": traffic_factor,
            "distances_km": base_d,
            "durations_min": base_t,
            "cache_hit": matrix_cache_hit,
        }
        use_matrix = True

    ortools_result: dict[str, Any] | None = None
    fallback_reason: str | None = None
    if force_greedy:
        fallback_reason = "greedy_forced_for_comparison"
    elif not HAS_ORTOOLS:
        fallback_reason = "ortools_unavailable"
    elif orders and riders:
        try:
            ortools_result = solve_pickup_delivery_ortools(
                orders,
                riders,
                traffic_factor,
                weather_factor,
                road_matrix=solver_matrix,
            )
            if ortools_result is None:
                fallback_reason = "ortools_returned_no_solution"
        except Exception as exc:
            ortools_result = None
            fallback_reason = f"ortools_error:{type(exc).__name__}"

    use_ortools = ortools_result is not None
    ortools_map = ortools_result["assignments"] if use_ortools else {}
    solver_used = ortools_result["solver"] if use_ortools else f"greedy-fallback-{model_version}"

    state: dict[str, dict[str, Any]] = {}
    for r in riders:
        state[r["id"]] = {
            "rider": r,
            "lat": float(r.get("lat", 12.9716)),
            "lng": float(r.get("lng", 77.5946)),
            "load_kg": float(r.get("current_load_kg", 0.0)),
            "load_vol": float(r.get("current_load_vol", 0.0)),
            "current_cod": float(r.get("current_cod", 0.0)),
            "hours_used": float(r.get("hours_used", 0.0)),
            "assigned_count": int(r.get("active_orders", 0)),
        }

    sorted_orders = sorted(
        orders,
        key=lambda o: (
            -URGENCY_LEVEL.get(str(o.get("urgency", "normal")).lower(), 1),
            -int(bool(o.get("is_bulky"))),
            -int(bool(o.get("temp_control"))),
            -int(bool(o.get("fragile"))),
            str(o.get("id", "")),
        ),
    )

    suggestions: list[dict[str, Any]] = []
    unassigned: list[dict[str, Any]] = []

    for order in sorted_orders:
        candidates: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        gates_fired: set[str] = set()

        for rider_id, st in state.items():
            rider = st["rider"]
            # For OR-Tools primary path, evaluate against the rider's initial state so
            # valid P1->D1->P2->D2 routes aren't falsely rejected by greedy cumulative load.
            if use_ortools:
                eval_lat, eval_lng = float(rider.get("lat", 12.9716)), float(rider.get("lng", 77.5946))
                eval_load_kg = float(rider.get("current_load_kg", 0.0))
                eval_load_vol = float(rider.get("current_load_vol", 0.0))
                eval_cod = float(rider.get("current_cod", 0.0))
                eval_hours = float(rider.get("hours_used", 0.0))
                eval_cnt = int(rider.get("active_orders", 0))
            else:
                eval_lat, eval_lng = st["lat"], st["lng"]
                eval_load_kg, eval_load_vol = st["load_kg"], st["load_vol"]
                eval_cod, eval_hours, eval_cnt = st["current_cod"], st["hours_used"], st["assigned_count"]

            # Pass real road matrix distances & free-flow durations when available (for rider's initial position)
            rd_p = rd_d = rt_p = rt_d = None
            if use_matrix and road_matrix and eval_lat == float(rider.get("lat", 12.9716)) and eval_lng == float(rider.get("lng", 77.5946)):
                ri_m = rider_idx_map[rider_id]
                oi_m = order_idx_map[order["id"]]
                p_m = len(riders) + oi_m
                d_m = len(riders) + len(orders) + oi_m
                rd_p = float(road_matrix["distances_km"][ri_m][p_m])
                rd_d = float(road_matrix["distances_km"][p_m][d_m])
                rt_p = float(road_matrix["durations_min"][ri_m][p_m])
                rt_d = float(road_matrix["durations_min"][p_m][d_m])

            cand, violations = _evaluate_candidate(
                rider,
                order,
                eval_lat,
                eval_lng,
                eval_load_kg,
                eval_load_vol,
                eval_cod,
                eval_hours,
                eval_cnt,
                traffic_factor,
                weather_factor,
                avg_speed_kmh,
                artifact,
                road_dist_to_pickup_km=rd_p,
                road_pickup_to_drop_km=rd_d,
                road_base_min_to_pickup=rt_p,
                road_base_min_pickup_to_drop=rt_d,
                includes_live_traffic=matrix_live_traffic,
            )
            if violations:
                gates_fired.update(violations)
                rejected.append({"rider_id": rider_id, "rider_name": rider.get("name", rider_id), "reasons": violations})
            elif cand is not None:
                candidates.append(cand)

        # Greedy fallback ranks by lowest operating cost + ETA (synthetic suitability deprecated!)
        candidates.sort(key=lambda c: (c["cost_breakdown"]["total_inr"], c["eta_minutes"]))

        chosen = None
        batched_orders = 1
        stop_sequence = None
        route_eta_override: int | None = None
        route_km_override: float | None = None

        if use_ortools:
            # OR-Tools is authoritative: NEVER silently fall back to greedy when OR-Tools drops an order.
            if order["id"] in ortools_map:
                ot = ortools_map[order["id"]]
                chosen = next((c for c in candidates if c["rider_id"] == ot["rider_id"]), None)
                batched_orders = ot.get("batched_orders", 1)
                stop_sequence = ot.get("stop_sequence")
                route_eta_override = ot.get("route_eta_min")
                route_km_override = ot.get("route_km")
        elif candidates:
            # Explicit labelled greedy fallback (only when OR-Tools is unavailable, errored, or forced off)
            chosen = candidates[0]

        if chosen is not None:
            st = state[chosen["rider_id"]]
            if not use_ortools:
                st["lat"] = float(order["drop_lat"])
                st["lng"] = float(order["drop_lng"])
                st["load_kg"] += float(order.get("weight_kg", 0.0))
                st["load_vol"] += float(order.get("volume_m3", 0.0))
                st["current_cod"] += float(order.get("cod_amount", 0.0))
                st["hours_used"] += chosen["trip_hours"]
                st["assigned_count"] += 1

            eff_eta = int(route_eta_override) if route_eta_override is not None else chosen["eta_minutes"]
            eff_km = float(route_km_override) if (route_km_override is not None and batched_orders == 1) else chosen["distance_km"]
            cost_bd = compute_trip_cost_breakdown(
                chosen["vehicle_type"],
                eff_km,
                eff_eta,
                batched_orders=batched_orders,
                urgency=str(order.get("urgency", "normal")),
                cost_override=st["rider"],
            )
            reason_parts = [
                f"Solver {solver_used}",
                f"AI score {chosen['predicted_score']:.1f}/100",
                f"Cost ₹{cost_bd['total_inr']:.0f} ({chosen['vehicle_type']})",
                f"{chosen['pickup_distance_km']:.2f} km to pickup",
                f"ETA ~{eff_eta} min",
            ]
            if fallback_reason:
                reason_parts.append(f"fallback={fallback_reason}")
            if order.get("is_bulky"):
                reason_parts.append("bulky-class matched")
            if order.get("narrow_lane"):
                reason_parts.append("narrow-lane allowed")
            if batched_orders > 1:
                reason_parts.append(f"OR-Tools batched ({batched_orders} orders)")
            if order.get("temp_control"):
                reason_parts.append("cold-chain matched")
            if order.get("fragile"):
                reason_parts.append("fragile-qualified")

            base_eta_shadow = int(round((chosen["distance_km"] / avg_speed_kmh) * 60.0 + 5.0))
            shadow_pred = {
                "model_version": model_version,
                "data_origin": "baseline-synthetic",
                "shadow_mode": not use_ml_eta_in_solver,
                "ml_eta_min": chosen["eta_minutes"],
                "baseline_eta_min": base_eta_shadow,
                "ml_eta_delta_min": round(chosen["eta_minutes"] - base_eta_shadow, 1),
                "synthetic_suitability_deprecated": chosen["predicted_score"],
            }

            suggestions.append(
                {
                    "order_id": order["id"],
                    "rider_id": chosen["rider_id"],
                    "rider_name": chosen["rider_name"],
                    "vehicle_type": chosen["vehicle_type"],
                    "distance_km": round(eff_km, 2),
                    "pickup_distance_km": chosen["pickup_distance_km"],
                    "eta_minutes": eff_eta,
                    "predicted_score": chosen["predicted_score"],
                    "confidence": round(min(0.99, max(0.3, chosen["predicted_score"] / 100.0)), 3),
                    "estimated_cost_inr": cost_bd["total_inr"],
                    "cost_breakdown": cost_bd,
                    "solver_used": solver_used,
                    "fallback_reason": fallback_reason,
                    "model_version": model_version,
                    "data_origin": "baseline-synthetic",
                    "shadow_prediction": shadow_pred,
                    "route_id": f"{matrix_source}-{order['id'][:6]}",
                    "route_summary": {
                        "distance_km": round(eff_km, 2),
                        "eta_min": eff_eta,
                        "batched_orders": batched_orders,
                        "stop_sequence": stop_sequence,
                        "matrix_source": matrix_source,
                        "matrix_cache_hit": matrix_cache_hit,
                    },
                    "traffic_snapshot": traffic_snapshot,
                    "weather_snapshot": weather_snapshot,
                    "safety_gates_fired": sorted(gates_fired),
                    "reason": "; ".join(reason_parts),
                    "features": chosen["features"],
                    "alternatives": [
                        {
                            "rider_id": c["rider_id"],
                            "rider_name": c["rider_name"],
                            "vehicle_type": c["vehicle_type"],
                            "estimated_cost_inr": c["cost_breakdown"]["total_inr"],
                            "predicted_score": c["predicted_score"],
                            "eta_minutes": c["eta_minutes"],
                        }
                        for c in candidates
                        if c["rider_id"] != chosen["rider_id"]
                    ][:3],
                    "rejected_riders": rejected,
                }
            )
        else:
            if use_ortools and candidates:
                reason_list = ["OR-Tools dropped order due to fleet capacity/COD/shift limits"]
                explanation = "Could not assign (OR-Tools): fleet capacity, COD cap, or shift limit reached"
            else:
                reason_list = sorted(gates_fired) if gates_fired else ["No on-shift riders available"]
                explanation = "Could not assign: " + ", ".join(reason_list)
            unassigned.append(
                {
                    "order_id": order["id"],
                    "solver_used": solver_used,
                    "fallback_reason": fallback_reason,
                    "reasons": reason_list,
                    "safety_gates_fired": reason_list,
                    "rejected_riders": rejected,
                    "explanation": explanation,
                }
            )

    return {
        "solver": solver_used,
        "solver_used": solver_used,
        "fallback_reason": fallback_reason,
        "matrix_source": matrix_source,
        "matrix_cache_hit": matrix_cache_hit,
        "includes_live_traffic": matrix_live_traffic,
        "ortools_available": HAS_ORTOOLS,
        "routes": ortools_result["routes"] if use_ortools else {},
        "model_version": model_version,
        "ml_loaded": artifact is not None,
        "traffic_factor": traffic_factor,
        "weather_factor": weather_factor,
        "suggestions": suggestions,
        "unassigned": unassigned,
    }
