"""Pickup-and-delivery dispatch engine combining OR-Tools batching + ML scoring.

Hard operational constraints are enforced deterministically BEFORE optimization.
When OR-Tools is installed, it jointly solves pickup-and-delivery batching
(who takes what and in what stop order) under capacity, cold-chain, COD, and
shift limits. When OR-Tools is unavailable (e.g. Python 3.14 Windows), falls
back cleanly to ML-ranked greedy dispatch.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from ortools_solver import HAS_ORTOOLS, solve_pickup_delivery_ortools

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


def get_model_info() -> dict[str, Any]:
    artifact, meta = _load_model()
    base = dict(meta) if (artifact and meta) else {
        "version": "heuristic-fallback-v1",
        "algorithm": "Deterministic weighted constraint heuristic",
        "training_strategy": "Run python dispatch/train_model.py to train local ML artifact",
    }
    base["loaded"] = artifact is not None
    base["ortools_available"] = HAS_ORTOOLS
    base["warning"] = "Synthetic training metrics validate the pipeline only — not real-world accuracy."
    return base


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _vehicle_match_score(rider: dict[str, Any], order: dict[str, Any]) -> float:
    if order.get("temp_control") and rider.get("cold_chain"):
        return 1.0
    weight = float(order.get("weight_kg", 1.0))
    cap = float(rider.get("capacity_kg", 50.0))
    vtype = str(rider.get("vehicle_type", "")).lower()
    if weight <= 5 and vtype in ("ev_scooter", "bike", "cargo_bike", "motorbike"):
        return 1.0
    if weight > 25 and cap >= 80:
        return 1.0
    if weight > 10 and vtype in ("bike",):
        return 0.6
    return 0.85


def _check_constraints(
    rider: dict[str, Any],
    order: dict[str, Any],
    load_kg: float,
    load_vol: float,
    hours_used: float,
    trip_hours: float,
) -> list[str]:
    reasons: list[str] = []
    if not rider.get("on_shift", False):
        reasons.append("Rider is off shift")
    if order.get("temp_control") and not rider.get("cold_chain", False):
        reasons.append("No cold storage")
    if order.get("fragile") and float(rider.get("trust_score", 0.0)) < 0.75:
        reasons.append("Trust score below 0.75 for fragile order")
    if load_kg + float(order.get("weight_kg", 0.0)) > float(rider.get("capacity_kg", 0.0)):
        reasons.append("Too heavy for vehicle capacity")
    if load_vol + float(order.get("volume_m3", 0.0)) > float(rider.get("capacity_vol", 0.0)):
        reasons.append("Exceeds vehicle volume capacity")
    cod_amount = float(order.get("cod_amount", 0.0))
    if cod_amount > 0 and (float(rider.get("current_cod", 0.0)) + cod_amount) > float(rider.get("cod_cap", 0.0)):
        reasons.append("COD cap reached")
    if hours_used + trip_hours > float(rider.get("shift_hours_limit", 8.0)):
        reasons.append("Shift ending soon")
    return reasons


def _predict_pair(feature_map: dict[str, float], artifact: dict[str, Any] | None) -> tuple[float, float]:
    if artifact is not None:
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
            82.0
            - feature_map["dist_to_pickup_km"] * 3.0
            - feature_map["rider_active_load"] * 6.0
            + (feature_map["rider_trust_score"] - 0.75) * 30.0
            + (feature_map["vehicle_type_match"] - 0.75) * 20.0,
        ),
    )
    return round(score, 2), round(eta, 1)


def _cost_breakdown(total_km: float, eta_min: float, batched_orders: int, urgency: str) -> dict[str, float]:
    distance_cost = round(total_km * 10.5, 2)
    time_cost = round(eta_min * 1.4, 2)
    lateness_penalty = round(15.0 if urgency in ("urgent", "critical") and eta_min > 30 else 0.0, 2)
    batching_saving = round((batched_orders - 1) * 18.0 if batched_orders > 1 else 0.0, 2)
    return {
        "base_fare_inr": 25.0,
        "distance_cost_inr": distance_cost,
        "time_cost_inr": time_cost,
        "lateness_penalty_inr": lateness_penalty,
        "batching_saving_inr": batching_saving,
        "total_inr": round(max(25.0, 25.0 + distance_cost + time_cost + lateness_penalty - batching_saving), 2),
    }


def solve_dispatch(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
) -> dict[str, Any]:
    artifact, _meta = _load_model()
    model_version = artifact["version"] if artifact else "heuristic-fallback-v1"
    traffic_factor = max(0.5, float(traffic_factor))
    weather_factor = max(0.5, float(weather_factor))
    avg_speed_kmh = max(8.0, 28.0 / (traffic_factor * weather_factor))
    now_iso = datetime.now(timezone.utc).isoformat()

    traffic_snapshot = {"ratio": traffic_factor, "source": "configured_parameter", "recorded_at": now_iso}
    weather_snapshot = {"factor": weather_factor, "source": "configured_parameter", "recorded_at": now_iso}

    # Attempt OR-Tools pickup-and-delivery batching first when installed
    ortools_result = solve_pickup_delivery_ortools(orders, riders, traffic_factor, weather_factor)
    ortools_map = ortools_result["assignments"] if ortools_result else {}
    solver_used = ortools_result["solver"] if ortools_result else f"ml-greedy-{model_version}"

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
            dist_to_pickup = haversine_km(st["lat"], st["lng"], order["pickup_lat"], order["pickup_lng"])
            pickup_to_drop = haversine_km(order["pickup_lat"], order["pickup_lng"], order["drop_lat"], order["drop_lng"])
            total_km = dist_to_pickup + pickup_to_drop
            trip_hours = (total_km / avg_speed_kmh) + 0.12

            rider_snapshot = {**rider, "current_cod": st["current_cod"]}
            violations = _check_constraints(rider_snapshot, order, st["load_kg"], st["load_vol"], st["hours_used"], trip_hours)
            if violations:
                gates_fired.update(violations)
                rejected.append({"rider_id": rider_id, "rider_name": rider.get("name", rider_id), "reasons": violations})
                continue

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
                "rider_trust_score": float(rider.get("trust_score", 0.85)),
                "rider_active_load": float(st["assigned_count"]),
                "cod_utilization": min(1.0, (st["current_cod"] + float(order.get("cod_amount", 0.0))) / cod_cap),
                "battery_or_fuel_pct": float(rider.get("battery_pct", 85.0)) / 100.0,
                "shift_remaining_pct": max(0.05, (shift_lim - st["hours_used"]) / shift_lim),
                "vehicle_type_match": _vehicle_match_score(rider, order),
            }
            ml_score, pred_eta = _predict_pair(features, artifact)
            candidates.append(
                {
                    "rider_id": rider_id,
                    "rider_name": rider.get("name", rider_id),
                    "vehicle_type": rider.get("vehicle_type", "ev_scooter"),
                    "distance_km": round(total_km, 2),
                    "pickup_distance_km": round(dist_to_pickup, 2),
                    "eta_minutes": max(5, int(round(pred_eta))),
                    "predicted_score": ml_score,
                    "trip_hours": trip_hours,
                    "features": features,
                }
            )

        candidates.sort(key=lambda c: -c["predicted_score"])

        # Prefer OR-Tools winning rider if available & feasible, otherwise top ML candidate
        chosen = None
        batched_orders = 1
        stop_sequence: list[dict[str, Any]] | None = None
        if order["id"] in ortools_map:
            ot = ortools_map[order["id"]]
            chosen = next((c for c in candidates if c["rider_id"] == ot["rider_id"]), None)
            batched_orders = ot.get("batched_orders", 1)
            stop_sequence = ot.get("stop_sequence")
        if chosen is None and candidates:
            chosen = candidates[0]

        if chosen is not None:
            st = state[chosen["rider_id"]]
            st["lat"] = float(order["drop_lat"])
            st["lng"] = float(order["drop_lng"])
            st["load_kg"] += float(order.get("weight_kg", 0.0))
            st["load_vol"] += float(order.get("volume_m3", 0.0))
            st["current_cod"] += float(order.get("cod_amount", 0.0))
            st["hours_used"] += chosen["trip_hours"]
            st["assigned_count"] += 1

            cost_bd = _cost_breakdown(chosen["distance_km"], chosen["eta_minutes"], batched_orders, str(order.get("urgency", "normal")))
            reason_parts = [
                f"AI score {chosen['predicted_score']:.1f}/100",
                f"{chosen['pickup_distance_km']:.2f} km to pickup",
                f"ETA ~{chosen['eta_minutes']} min",
                f"trust {chosen['features']['rider_trust_score']:.2f}",
            ]
            if batched_orders > 1:
                reason_parts.append(f"OR-Tools batched ({batched_orders} orders)")
            if order.get("temp_control"):
                reason_parts.append("cold-chain matched")
            if order.get("fragile"):
                reason_parts.append("fragile-qualified")

            suggestions.append(
                {
                    "order_id": order["id"],
                    "rider_id": chosen["rider_id"],
                    "rider_name": chosen["rider_name"],
                    "vehicle_type": chosen["vehicle_type"],
                    "distance_km": chosen["distance_km"],
                    "pickup_distance_km": chosen["pickup_distance_km"],
                    "eta_minutes": chosen["eta_minutes"],
                    "predicted_score": chosen["predicted_score"],
                    "confidence": round(min(0.99, max(0.3, chosen["predicted_score"] / 100.0)), 3),
                    "estimated_cost_inr": cost_bd["total_inr"],
                    "cost_breakdown": cost_bd,
                    "solver_used": solver_used,
                    "model_version": model_version,
                    "route_id": f"haversine-{order['id'][:6]}",
                    "route_summary": {
                        "distance_km": chosen["distance_km"],
                        "eta_min": chosen["eta_minutes"],
                        "batched_orders": batched_orders,
                        "stop_sequence": stop_sequence,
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
                            "predicted_score": c["predicted_score"],
                            "eta_minutes": c["eta_minutes"],
                            "pickup_distance_km": c["pickup_distance_km"],
                        }
                        for c in candidates
                        if c["rider_id"] != chosen["rider_id"]
                    ][:3],
                    "rejected_riders": rejected,
                }
            )
        else:
            reason_list = sorted(gates_fired) if gates_fired else ["No on-shift riders available"]
            unassigned.append(
                {
                    "order_id": order["id"],
                    "reasons": reason_list,
                    "safety_gates_fired": reason_list,
                    "rejected_riders": rejected,
                    "explanation": "Could not assign: " + ", ".join(reason_list),
                }
            )

    return {
        "solver": solver_used,
        "ortools_available": HAS_ORTOOLS,
        "model_version": model_version,
        "ml_loaded": artifact is not None,
        "traffic_factor": traffic_factor,
        "weather_factor": weather_factor,
        "suggestions": suggestions,
        "unassigned": unassigned,
    }
