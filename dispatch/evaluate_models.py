"""Offline model evaluation & strategy replay harness (Steps 5 & 6).

Two capabilities:
1. Time-based ETA evaluation (`evaluate_eta_records`):
   - Splits rows chronologically (older rows = train window, newer rows = held-out test window).
   - Computes MAE, P90 absolute error, and bias (predicted - actual).
   - Compares the candidate ML ETA model against two required baselines:
     (a) Routing API ETA baseline
     (b) Constant-speed straight-line ETA baseline
   - Explicitly flags `ship_recommended: False` if ML ETA does not beat the routing API baseline.

2. Strategy replay (`replay_strategies`):
   - Replays the exact same batch of orders & riders through:
     - `greedy` (cost-ordered fallback)
     - `ortools` (OR-Tools PDPTW with road matrix / haversine)
     - `ortools_plus_ml` (OR-Tools PDPTW with ML ETA fed into solver durations)
   - Reports total operating cost (INR), on-time %, assigned count, and hard-constraint violations
     (must ALWAYS be 0).

NOTE: When run without real exported outcomes, this script uses deterministic replay scenarios
purely to verify the harness. Never cite synthetic replay numbers as real-world accuracy.

Usage:
    python dispatch/evaluate_models.py
    python dispatch/evaluate_models.py --outcomes exports/latest/assignment_outcomes.jsonl \
        --decisions exports/latest/dispatch_decision_logs.jsonl
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path
from typing import Any

DISPATCH_DIR = str(Path(__file__).resolve().parent)
if DISPATCH_DIR not in sys.path:
    sys.path.insert(0, DISPATCH_DIR)

from eligibility import check_eligibility, get_vehicle_cost_profile, scale_travel_time_for_vehicle  # noqa: E402
from engine import solve_dispatch  # noqa: E402
from ortools_solver import HAS_ORTOOLS, SERVICE_TIME_MIN, URGENCY_SLA_MINUTES, haversine_km  # noqa: E402


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = (len(s) - 1) * p
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (idx - lo)


def _eta_metrics(actuals: list[float], preds: list[float]) -> dict[str, float]:
    errs = [p - a for a, p in zip(actuals, preds)]
    abs_errs = [abs(e) for e in errs]
    return {
        "n": len(actuals),
        "mae_min": round(sum(abs_errs) / max(1, len(abs_errs)), 3),
        "p90_abs_error_min": round(_percentile(abs_errs, 0.90), 3),
        "bias_min": round(sum(errs) / max(1, len(errs)), 3),
    }


def evaluate_eta_records(records: list[dict[str, Any]], test_fraction: float = 0.25) -> dict[str, Any]:
    """Chronological split evaluation of ML ETA vs routing API ETA vs constant-speed ETA.

    Each record requires:
      - `created_at` (ISO timestamp string for sorting)
      - `actual_duration_min` (float)
      - `ml_eta_min` (float)
      - `routing_eta_min` (float)
      - `total_km` (float)
    """
    valid = [
        r for r in records
        if r.get("actual_duration_min") is not None
        and r.get("ml_eta_min") is not None
        and r.get("routing_eta_min") is not None
        and r.get("total_km") is not None
    ]
    valid.sort(key=lambda r: str(r.get("created_at", "")))
    if len(valid) < 4:
        return {
            "status": "insufficient_real_outcomes",
            "valid_rows": len(valid),
            "ship_recommended": False,
            "reason": "Collect at least 20-50 real delivered orders before promoting an ETA model.",
        }

    split_idx = max(1, min(len(valid) - 1, int(round(len(valid) * (1.0 - test_fraction)))))
    test_rows = valid[split_idx:]
    actuals = [float(r["actual_duration_min"]) for r in test_rows]
    ml_preds = [float(r["ml_eta_min"]) for r in test_rows]
    routing_preds = [float(r["routing_eta_min"]) for r in test_rows]
    # Constant-speed straight-line baseline (28 km/h + 5 min pickup/drop buffer)
    const_preds = [(float(r["total_km"]) / 28.0) * 60.0 + 5.0 for r in test_rows]

    ml_m = _eta_metrics(actuals, ml_preds)
    rt_m = _eta_metrics(actuals, routing_preds)
    cs_m = _eta_metrics(actuals, const_preds)

    beats_routing = ml_m["mae_min"] < rt_m["mae_min"]
    return {
        "status": "evaluated_time_split",
        "split_method": "chronological (older train window -> newer held-out test window)",
        "train_rows": split_idx,
        "test_rows": len(test_rows),
        "ml_eta": ml_m,
        "baseline_routing_api": rt_m,
        "baseline_constant_speed_28kmh": cs_m,
        "beats_routing_api_baseline": beats_routing,
        "ship_recommended": beats_routing,
        "decision_rule": "Ship ML ETA only when MAE beats routing-API ETA on held-out real deliveries.",
    }


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def join_exported_outcomes(decisions_path: Path, outcomes_path: Path) -> list[dict[str, Any]]:
    decisions = _load_jsonl(decisions_path)
    outcomes = _load_jsonl(outcomes_path)
    by_order: dict[str, dict[str, Any]] = {}
    for d in decisions:
        oid = d.get("order_id")
        if oid and d.get("mode") in ("ai_auto", "ai_suggested_approved", "manual"):
            by_order[oid] = d

    joined: list[dict[str, Any]] = []
    for o in outcomes:
        if o.get("final_status") != "DELIVERED" or o.get("actual_duration_min") is None:
            continue
        d = by_order.get(o.get("order_id"))
        if not d:
            continue
        shadow = d.get("shadow_prediction") or {}
        route_summary = d.get("route_summary") or {}
        fs = d.get("feature_snapshot") or {}
        total_km = float(route_summary.get("distance_km") or (fs.get("dist_to_pickup_km", 0) + fs.get("pickup_to_drop_km", 0)) or 0.0)
        routing_eta = route_summary.get("eta_min") or d.get("predicted_eta_min")
        ml_eta = shadow.get("ml_eta_min") or d.get("predicted_eta_min")
        if routing_eta is None or ml_eta is None or total_km <= 0:
            continue
        joined.append({
            "created_at": o.get("created_at") or d.get("created_at"),
            "order_id": o.get("order_id"),
            "actual_duration_min": float(o["actual_duration_min"]),
            "ml_eta_min": float(ml_eta),
            "routing_eta_min": float(routing_eta),
            "total_km": total_km,
        })
    return joined


def _summarize_dispatch_result(
    res: dict[str, Any],
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
) -> dict[str, Any]:
    order_map = {o["id"]: o for o in orders}
    rider_map = {r["id"]: r for r in riders}
    suggestions = res.get("suggestions", [])

    violations = 0
    total_cost_inr = 0.0
    on_time = 0
    routes = res.get("routes") or {}

    if routes:
        for rid, stop_seq in routes.items():
            r = rider_map[rid]
            vtype = str(r.get("vehicle_type", "ev_scooter"))
            prof = get_vehicle_cost_profile(vtype, r)
            total_cost_inr += prof["base_fare_inr"]
            cur_lat, cur_lng = float(r["lat"]), float(r["lng"])
            elapsed_min = 0.0
            load_kg = float(r.get("current_load_kg", 0.0))
            load_vol = float(r.get("current_load_vol", 0.0))
            cur_cod = float(r.get("current_cod", 0.0))
            hours_used = float(r.get("hours_used", 0.0))

            for stop in stop_seq:
                o = order_map[stop["order_id"]]
                if stop["type"] == "pickup":
                    tlat, tlng = float(o["pickup_lat"]), float(o["pickup_lng"])
                else:
                    tlat, tlng = float(o["drop_lat"]), float(o["drop_lng"])
                km = haversine_km(cur_lat, cur_lng, tlat, tlng)
                leg_min = scale_travel_time_for_vehicle((km / 28.0) * 60.0, vtype, traffic_factor, weather_factor)
                leg_h = (leg_min + SERVICE_TIME_MIN) / 60.0
                if stop["type"] == "pickup":
                    v = check_eligibility({**r, "current_cod": cur_cod}, o, load_kg, load_vol, hours_used, leg_h)
                    violations += len(v)
                    load_kg += float(o.get("weight_kg", 0.0))
                    load_vol += float(o.get("volume_m3", 0.0))
                    cur_cod += float(o.get("cod_amount", 0.0))
                else:
                    load_kg = max(0.0, load_kg - float(o.get("weight_kg", 0.0)))
                    load_vol = max(0.0, load_vol - float(o.get("volume_m3", 0.0)))
                elapsed_min += leg_min + SERVICE_TIME_MIN
                hours_used += leg_h
                total_cost_inr += km * prof["cost_per_km_inr"] + (leg_min + SERVICE_TIME_MIN) * prof["cost_per_min_inr"]
                if stop["type"] == "drop":
                    sla = URGENCY_SLA_MINUTES.get(str(o.get("urgency", "normal")).lower(), 60)
                    if elapsed_min <= sla:
                        on_time += 1
                cur_lat, cur_lng = tlat, tlng
    else:
        for s in suggestions:
            r = rider_map[s["rider_id"]]
            o = order_map[s["order_id"]]
            violations += len(check_eligibility(r, o))
            total_cost_inr += float((s.get("cost_breakdown") or {}).get("total_inr", s.get("estimated_cost_inr", 0.0)))
            sla = URGENCY_SLA_MINUTES.get(str(o.get("urgency", "normal")).lower(), 60)
            if float(s.get("eta_minutes", 999)) <= sla:
                on_time += 1

    assigned = len(suggestions)
    return {
        "solver_used": res.get("solver_used"),
        "assigned": assigned,
        "unassigned": len(orders) - assigned,
        "total_cost_inr": round(total_cost_inr, 2),
        "cost_per_delivery_inr": round(total_cost_inr / max(1, assigned), 2),
        "on_time_pct": round((on_time / max(1, assigned)) * 100.0, 1),
        "constraint_violations": violations,
    }


def _generate_replay_scenario(seed: int = 42, n_orders: int = 12, n_riders: int = 6) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(seed)
    fleet = [
        ("ev_scooter", 25.0, 0.4, False),
        ("ev_scooter", 25.0, 0.4, True),
        ("bike", 25.0, 0.4, False),
        ("motorbike", 30.0, 0.5, True),
        ("tempo", 250.0, 3.0, False),
        ("refrigerated_van", 400.0, 5.0, True),
    ]
    riders = []
    for i in range(n_riders):
        vtype, cap_kg, cap_vol, cold = fleet[i % len(fleet)]
        riders.append({
            "id": f"r-{i}",
            "name": f"Rider {i}",
            "vehicle_type": vtype,
            "lat": 12.965 + rng.uniform(-0.02, 0.02),
            "lng": 77.590 + rng.uniform(-0.02, 0.02),
            "on_shift": True,
            "capacity_kg": cap_kg,
            "capacity_vol": cap_vol,
            "cold_chain": cold,
            "trust_score": rng.choice([0.82, 0.90, 0.96]),
            "cod_cap": 8000.0,
            "current_cod": rng.choice([0.0, 500.0, 1500.0]),
            "shift_hours_limit": 8.0,
            "hours_used": rng.uniform(0.0, 2.0),
            "current_load_kg": 0.0,
            "current_load_vol": 0.0,
        })
    orders = []
    for i in range(n_orders):
        # Cluster pickups into 3 zones so batching benefits show clearly
        cluster = i % 3
        clat = 12.971 + cluster * 0.008
        clng = 77.594 + cluster * 0.008
        is_bulky = (i == 10)
        narrow = (not is_bulky) and (i % 4 == 0)
        orders.append({
            "id": f"o-{i}",
            "pickup_lat": clat + rng.uniform(-0.002, 0.002),
            "pickup_lng": clng + rng.uniform(-0.002, 0.002),
            "drop_lat": clat + 0.015 + rng.uniform(-0.006, 0.006),
            "drop_lng": clng + 0.018 + rng.uniform(-0.006, 0.006),
            "weight_kg": 90.0 if is_bulky else rng.uniform(0.5, 6.0),
            "volume_m3": 0.8 if is_bulky else rng.uniform(0.01, 0.08),
            "fragile": i % 5 == 0,
            "temp_control": i % 6 == 0,
            "is_bulky": is_bulky,
            "narrow_lane": narrow,
            "urgency": rng.choice(["urgent", "high", "normal"]),
            "cod_amount": rng.choice([0.0, 0.0, 500.0, 1200.0]),
        })
    return orders, riders


def replay_strategies(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.25,
    weather_factor: float = 1.0,
) -> dict[str, Any]:
    greedy_res = solve_dispatch(orders, riders, traffic_factor, weather_factor, force_greedy=True, use_ml_eta_in_solver=False)
    out: dict[str, Any] = {
        "data_origin": "synthetic-replay-pipeline-check",
        "warning": "Pipeline verification only — do NOT report synthetic replay metrics as real-world accuracy.",
        "order_count": len(orders),
        "rider_count": len(riders),
        "ortools_available": HAS_ORTOOLS,
        "greedy": _summarize_dispatch_result(greedy_res, orders, riders, traffic_factor, weather_factor),
    }
    if HAS_ORTOOLS:
        ort_res = solve_dispatch(orders, riders, traffic_factor, weather_factor, force_greedy=False, use_ml_eta_in_solver=False)
        ort_ml_res = solve_dispatch(orders, riders, traffic_factor, weather_factor, force_greedy=False, use_ml_eta_in_solver=True)
        out["ortools"] = _summarize_dispatch_result(ort_res, orders, riders, traffic_factor, weather_factor)
        out["ortools_plus_ml_eta"] = _summarize_dispatch_result(ort_ml_res, orders, riders, traffic_factor, weather_factor)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate ETA models (time split) and replay dispatch strategies.")
    parser.add_argument("--decisions", type=Path, default=None, help="Path to exported dispatch_decision_logs.jsonl")
    parser.add_argument("--outcomes", type=Path, default=None, help="Path to exported assignment_outcomes.jsonl")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    report: dict[str, Any] = {}
    if args.decisions and args.outcomes:
        joined = join_exported_outcomes(args.decisions, args.outcomes)
        report["eta_evaluation"] = evaluate_eta_records(joined)
    else:
        report["eta_evaluation"] = {
            "status": "skipped_no_real_exports",
            "hint": "Pass --decisions and --outcomes from export_training_data.py once real deliveries exist.",
        }

    orders, riders = _generate_replay_scenario(seed=args.seed)
    report["strategy_replay"] = replay_strategies(orders, riders)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
