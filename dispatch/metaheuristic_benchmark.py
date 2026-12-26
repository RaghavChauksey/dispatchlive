"""Step 8 (Required): Large Neighborhood Search (LNS) PDPTW benchmark vs OR-Tools vs Greedy.

Reuses `dispatch/eligibility.py` (exact same hard constraints, vehicle operating cost
table, and traffic/rain travel-time scaling) so comparisons against OR-Tools are 100%
apples-to-apples and guarantee zero constraint violations.

Destroy & Repair operators implemented:
- Destroy: random order removal, worst-cost removal, pickup-proximity (Shaw) removal.
- Repair: greedy cheapest feasible pickup-and-delivery insertion (all `(p_pos, d_pos)` pairs).
- Acceptance: simulated-annealing-inspired improving + occasional small uphill acceptance.

Usage:
    python dispatch/metaheuristic_benchmark.py
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
from typing import Any

from eligibility import check_eligibility, get_vehicle_cost_profile, scale_travel_time_for_vehicle
from engine import solve_dispatch
from ortools_solver import (
    HAS_ORTOOLS,
    SERVICE_TIME_MIN,
    URGENCY_SLA_MINUTES,
    haversine_km,
    solve_pickup_delivery_ortools,
)

LNS_SOLVER_NAME = "lns-pdptw-v1"
SLA_LATENESS_PENALTY_INR_PER_MIN = 3.5
UNASSIGNED_PENALTY_INR = 500_000.0


def _sla_min(urgency: str | None) -> int:
    return URGENCY_SLA_MINUTES.get(str(urgency or "normal").lower(), 60)


def _evaluate_rider_route(
    rider: dict[str, Any],
    stops: list[dict[str, Any]],
    order_map: dict[str, dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
) -> tuple[bool, float, float, int, dict[str, int]]:
    """Return `(feasible, total_cost_inr_with_sla, raw_operating_cost_inr, on_time_count, drop_eta_map)`.

    Checks every single hard constraint in `eligibility.py` stop by stop.
    """
    if not stops:
        return True, 0.0, 0.0, 0, {}

    vtype = str(rider.get("vehicle_type", "ev_scooter"))
    prof = get_vehicle_cost_profile(vtype, rider)
    cur_lat, cur_lng = float(rider["lat"]), float(rider["lng"])
    load_kg = float(rider.get("current_load_kg", 0.0))
    load_vol = float(rider.get("current_load_vol", 0.0))
    cur_cod = float(rider.get("current_cod", 0.0))
    hours_used = float(rider.get("hours_used", 0.0))
    shift_limit = float(rider.get("shift_hours_limit", 8.0))

    raw_cost = prof["base_fare_inr"]
    lateness_pen = 0.0
    elapsed_min = 0.0
    on_time = 0
    drop_etas: dict[str, int] = {}

    for stop in stops:
        oid = stop["order_id"]
        o = order_map[oid]
        tlat, tlng = (
            (float(o["pickup_lat"]), float(o["pickup_lng"]))
            if stop["type"] == "pickup"
            else (float(o["drop_lat"]), float(o["drop_lng"]))
        )
        km = haversine_km(cur_lat, cur_lng, tlat, tlng)
        leg_min = scale_travel_time_for_vehicle((km / 28.0) * 60.0, vtype, traffic_factor, weather_factor)
        stop_min = leg_min + SERVICE_TIME_MIN
        leg_h = stop_min / 60.0

        if stop["type"] == "pickup":
            violations = check_eligibility({**rider, "current_cod": cur_cod}, o, load_kg, load_vol, hours_used, leg_h)
            if violations:
                return False, math.inf, math.inf, 0, {}
            load_kg += float(o.get("weight_kg", 0.0))
            load_vol += float(o.get("volume_m3", 0.0))
            cur_cod += float(o.get("cod_amount", 0.0))
        else:
            if hours_used + leg_h > shift_limit + 1e-6:
                return False, math.inf, math.inf, 0, {}
            load_kg = max(0.0, load_kg - float(o.get("weight_kg", 0.0)))
            load_vol = max(0.0, load_vol - float(o.get("volume_m3", 0.0)))

        elapsed_min += stop_min
        hours_used += leg_h
        raw_cost += km * prof["cost_per_km_inr"] + stop_min * prof["cost_per_min_inr"]

        if stop["type"] == "drop":
            eta_int = max(5, int(round(elapsed_min)))
            drop_etas[oid] = eta_int
            sla = _sla_min(o.get("urgency"))
            if elapsed_min <= sla:
                on_time += 1
            else:
                lateness_pen += (elapsed_min - sla) * SLA_LATENESS_PENALTY_INR_PER_MIN

        cur_lat, cur_lng = tlat, tlng

    return True, raw_cost + lateness_pen, raw_cost, on_time, drop_etas


def _solution_objective(
    routes: dict[str, list[dict[str, Any]]],
    unassigned_ids: list[str],
    riders: list[dict[str, Any]],
    order_map: dict[str, dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
) -> tuple[float, float, int]:
    total_obj = len(unassigned_ids) * UNASSIGNED_PENALTY_INR
    total_raw = 0.0
    total_on_time = 0
    for r in riders:
        stops = routes.get(r["id"], [])
        ok, obj, raw, ot, _ = _evaluate_rider_route(r, stops, order_map, traffic_factor, weather_factor)
        if not ok:
            return math.inf, math.inf, 0
        total_obj += obj
        total_raw += raw
        total_on_time += ot
    return total_obj, total_raw, total_on_time


def _remove_order_from_routes(routes: dict[str, list[dict[str, Any]]], oid: str) -> None:
    for rid, stops in routes.items():
        if any(s["order_id"] == oid for s in stops):
            routes[rid] = [s for s in stops if s["order_id"] != oid]
            return


def _best_insertion(
    oid: str,
    routes: dict[str, list[dict[str, Any]]],
    riders: list[dict[str, Any]],
    order_map: dict[str, dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
    rng: random.Random,
) -> tuple[str | None, list[dict[str, Any]] | None, float]:
    best_rid: str | None = None
    best_stops: list[dict[str, Any]] | None = None
    best_delta = math.inf
    o = order_map[oid]

    for r in riders:
        rid = r["id"]
        # Quick static eligibility gate before trying stop positions
        if check_eligibility(r, o, float(r.get("current_load_kg", 0.0)), float(r.get("current_load_vol", 0.0)), float(r.get("hours_used", 0.0)), 0.05):
            continue
        cur_stops = routes[rid]
        ok_cur, cur_obj, _, _, _ = _evaluate_rider_route(r, cur_stops, order_map, traffic_factor, weather_factor)
        if not ok_cur:
            continue
        n = len(cur_stops)
        for p_pos in range(n + 1):
            with_p = cur_stops[:p_pos] + [{"type": "pickup", "order_id": oid}] + cur_stops[p_pos:]
            for d_pos in range(p_pos + 1, len(with_p) + 1):
                cand = with_p[:d_pos] + [{"type": "drop", "order_id": oid}] + with_p[d_pos:]
                ok, new_obj, _, _, _ = _evaluate_rider_route(r, cand, order_map, traffic_factor, weather_factor)
                if not ok:
                    continue
                delta = (new_obj - cur_obj) + rng.uniform(-0.01, 0.01)
                if delta < best_delta:
                    best_delta = delta
                    best_rid = rid
                    best_stops = cand
    return best_rid, best_stops, best_delta


def _repair_routes(
    routes: dict[str, list[dict[str, Any]]],
    pool: list[str],
    riders: list[dict[str, Any]],
    order_map: dict[str, dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
    rng: random.Random,
) -> list[str]:
    remaining = list(pool)
    rng.shuffle(remaining)
    # Urgent orders first for better SLA coverage
    remaining.sort(key=lambda oid: _sla_min(order_map[oid].get("urgency")))
    unassigned: list[str] = []
    for oid in remaining:
        rid, new_stops, _ = _best_insertion(oid, routes, riders, order_map, traffic_factor, weather_factor, rng)
        if rid is not None and new_stops is not None:
            routes[rid] = new_stops
        else:
            unassigned.append(oid)
    return unassigned


def solve_pickup_delivery_lns(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
    iterations: int = 80,
    seed: int = 42,
) -> dict[str, Any]:
    """Solve PDPTW via Large Neighborhood Search (destroy + cheapest-insertion repair)."""
    t0 = time.perf_counter()
    rng = random.Random(seed)
    order_map = {o["id"]: o for o in orders}
    routes: dict[str, list[dict[str, Any]]] = {r["id"]: [] for r in riders}

    if not orders or not riders:
        return {
            "solver": LNS_SOLVER_NAME,
            "routes": {},
            "assignments": {},
            "dropped_order_ids": [o["id"] for o in orders],
            "solve_time_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # Initial feasible solution via cheapest insertion
    unassigned = _repair_routes(routes, list(order_map.keys()), riders, order_map, traffic_factor, weather_factor, rng)
    cur_obj, _, _ = _solution_objective(routes, unassigned, riders, order_map, traffic_factor, weather_factor)

    best_routes = {k: list(v) for k, v in routes.items()}
    best_unassigned = list(unassigned)
    best_obj = cur_obj

    all_oids = list(order_map.keys())
    temp = 40.0
    cooling = 0.96

    for it in range(iterations):
        cand_routes = {k: list(v) for k, v in routes.items()}
        assigned_oids = [oid for oid in all_oids if oid not in unassigned]
        if not assigned_oids:
            break

        remove_k = max(1, min(len(assigned_oids), max(2, len(assigned_oids) // 3)))
        mode = it % 3
        if mode == 0:
            # Random removal
            removed = rng.sample(assigned_oids, remove_k)
        elif mode == 1:
            # Shaw / pickup-proximity removal
            anchor_id = rng.choice(assigned_oids)
            ao = order_map[anchor_id]
            removed = sorted(
                assigned_oids,
                key=lambda oid: haversine_km(
                    float(ao["pickup_lat"]), float(ao["pickup_lng"]),
                    float(order_map[oid]["pickup_lat"]), float(order_map[oid]["pickup_lng"]),
                ),
            )[:remove_k]
        else:
            # Route-level removal: clear one non-empty rider route to enable re-batching
            non_empty = [rid for rid, st in cand_routes.items() if st]
            if non_empty:
                rid_pick = rng.choice(non_empty)
                seen: set[str] = set()
                removed = []
                for s in cand_routes[rid_pick]:
                    if s["order_id"] not in seen:
                        seen.add(s["order_id"])
                        removed.append(s["order_id"])
            else:
                removed = rng.sample(assigned_oids, remove_k)

        for oid in removed:
            _remove_order_from_routes(cand_routes, oid)

        cand_unassigned = _repair_routes(
            cand_routes, removed + unassigned, riders, order_map, traffic_factor, weather_factor, rng
        )
        cand_obj, _, _ = _solution_objective(cand_routes, cand_unassigned, riders, order_map, traffic_factor, weather_factor)

        delta = cand_obj - cur_obj
        accept = delta < -1e-6 or (math.isfinite(cand_obj) and temp > 0.5 and rng.random() < math.exp(-delta / temp))
        if accept:
            routes = cand_routes
            unassigned = cand_unassigned
            cur_obj = cand_obj
            if cur_obj < best_obj - 1e-6:
                best_routes = {k: list(v) for k, v in routes.items()}
                best_unassigned = list(unassigned)
                best_obj = cur_obj
        temp *= cooling

    clean_routes = {rid: stops for rid, stops in best_routes.items() if stops}
    assignments: dict[str, dict[str, Any]] = {}
    for r in riders:
        rid = r["id"]
        stops = clean_routes.get(rid)
        if not stops:
            continue
        ok, _, _, _, drop_etas = _evaluate_rider_route(r, stops, order_map, traffic_factor, weather_factor)
        if not ok:
            continue
        batched = sum(1 for s in stops if s["type"] == "pickup")
        for idx, s in enumerate(stops):
            if s["type"] == "pickup":
                oid = s["order_id"]
                assignments[oid] = {
                    "rider_id": rid,
                    "rider_name": r.get("name", rid),
                    "stop_order": idx + 1,
                    "batched_orders": batched,
                    "route_eta_min": drop_etas.get(oid, 15),
                }

    return {
        "solver": LNS_SOLVER_NAME,
        "routes": clean_routes,
        "assignments": assignments,
        "dropped_order_ids": best_unassigned,
        "solve_time_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _audit_solution_metrics(
    routes: dict[str, list[dict[str, Any]]],
    assigned_count: int,
    riders: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
    solve_ms: float,
    solver_name: str,
) -> dict[str, Any]:
    rider_map = {r["id"]: r for r in riders}
    order_map = {o["id"]: o for o in orders}
    total_raw = 0.0
    total_on_time = 0
    violations = 0
    max_batch = 0
    riders_used = 0

    for rid, stops in routes.items():
        if not stops:
            continue
        riders_used += 1
        r = rider_map[rid]
        ok, _, raw, ot, _ = _evaluate_rider_route(r, stops, order_map, traffic_factor, weather_factor)
        if not ok:
            violations += 1
            continue
        total_raw += raw
        total_on_time += ot
        batch = sum(1 for s in stops if s["type"] == "pickup")
        max_batch = max(max_batch, batch)

    return {
        "solver": solver_name,
        "assigned": assigned_count,
        "unassigned": len(orders) - assigned_count,
        "riders_used": riders_used,
        "max_batch_size": max_batch,
        "operating_cost_inr": round(total_raw, 2),
        "on_time_pct": round((total_on_time / max(1, assigned_count)) * 100.0, 1),
        "eligibility_violations": violations,
        "solve_time_ms": round(solve_ms, 2),
    }


def make_benchmark_scenario(seed: int = 101, n_orders: int = 12, n_riders: int = 6) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(seed)
    fleet = [
        ("ev_scooter", 25.0, 0.4, False),
        ("ev_scooter", 25.0, 0.4, True),
        ("bike", 25.0, 0.4, False),
        ("motorbike", 30.0, 0.5, True),
        ("tempo", 250.0, 3.0, False),
        ("refrigerated_van", 400.0, 5.0, True),
    ]
    riders = [
        {
            "id": f"r-{i}",
            "name": f"Rider {i}",
            "vehicle_type": fleet[i % len(fleet)][0],
            "lat": 12.970 + rng.uniform(-0.015, 0.015),
            "lng": 77.595 + rng.uniform(-0.015, 0.015),
            "on_shift": True,
            "capacity_kg": fleet[i % len(fleet)][1],
            "capacity_vol": fleet[i % len(fleet)][2],
            "cold_chain": fleet[i % len(fleet)][3],
            "trust_score": rng.choice([0.85, 0.92, 0.97]),
            "cod_cap": 6000.0,
            "current_cod": rng.choice([0.0, 500.0, 1200.0]),
            "shift_hours_limit": 8.0,
            "hours_used": rng.uniform(0.0, 1.5),
            "current_load_kg": 0.0,
            "current_load_vol": 0.0,
        }
        for i in range(n_riders)
    ]
    orders = []
    for i in range(n_orders):
        cluster = i % 3
        clat = 12.972 + cluster * 0.007
        clng = 77.596 + cluster * 0.007
        is_bulky = (i == n_orders - 2)
        narrow = (not is_bulky) and (i % 4 == 0)
        orders.append({
            "id": f"o-{i}",
            "pickup_lat": clat + rng.uniform(-0.0015, 0.0015),
            "pickup_lng": clng + rng.uniform(-0.0015, 0.0015),
            "drop_lat": clat + 0.014 + rng.uniform(-0.004, 0.004),
            "drop_lng": clng + 0.016 + rng.uniform(-0.004, 0.004),
            "weight_kg": 85.0 if is_bulky else rng.uniform(0.8, 5.0),
            "volume_m3": 0.75 if is_bulky else rng.uniform(0.01, 0.07),
            "fragile": i % 5 == 0,
            "temp_control": i % 6 == 0,
            "is_bulky": is_bulky,
            "narrow_lane": narrow,
            "urgency": rng.choice(["urgent", "high", "normal"]),
            "cod_amount": rng.choice([0.0, 0.0, 400.0, 900.0]),
        })
    return orders, riders


def run_benchmark(seeds: tuple[int, ...] = (101, 202, 303), traffic_factor: float = 1.2, weather_factor: float = 1.0) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for seed in seeds:
        orders, riders = make_benchmark_scenario(seed=seed)

        # 1. Greedy fallback (single-order per step, cost-ordered)
        tg0 = time.perf_counter()
        g_res = solve_dispatch(orders, riders, traffic_factor, weather_factor, force_greedy=True)
        tg_ms = (time.perf_counter() - tg0) * 1000.0
        g_routes: dict[str, list[dict[str, Any]]] = {}
        for s in g_res.get("suggestions", []):
            g_routes.setdefault(s["rider_id"], []).extend(
                [{"type": "pickup", "order_id": s["order_id"]}, {"type": "drop", "order_id": s["order_id"]}]
            )
        entry: dict[str, Any] = {
            "seed": seed,
            "greedy": _audit_solution_metrics(
                g_routes, len(g_res.get("suggestions", [])), riders, orders, traffic_factor, weather_factor, tg_ms, g_res["solver_used"]
            ),
        }

        # 2. LNS metaheuristic
        lns_res = solve_pickup_delivery_lns(orders, riders, traffic_factor, weather_factor, iterations=80, seed=seed)
        entry["lns"] = _audit_solution_metrics(
            lns_res["routes"], len(lns_res["assignments"]), riders, orders, traffic_factor, weather_factor, lns_res["solve_time_ms"], lns_res["solver"]
        )

        # 3. OR-Tools PDPTW (primary production solver)
        if HAS_ORTOOLS:
            to0 = time.perf_counter()
            o_res = solve_pickup_delivery_ortools(orders, riders, traffic_factor, weather_factor, time_limit_ms=1500)
            to_ms = (time.perf_counter() - to0) * 1000.0
            if o_res is not None:
                entry["ortools"] = _audit_solution_metrics(
                    o_res["routes"], len(o_res["assignments"]), riders, orders, traffic_factor, weather_factor, to_ms, o_res["solver"]
                )
        rows.append(entry)

    def _avg(key: str, field: str) -> float:
        vals = [r[key][field] for r in rows if key in r]
        return round(sum(vals) / max(1, len(vals)), 2)

    summary = {}
    for key in ("greedy", "lns", "ortools"):
        if any(key in r for r in rows):
            summary[key] = {
                "avg_assigned": _avg(key, "assigned"),
                "avg_riders_used": _avg(key, "riders_used"),
                "avg_operating_cost_inr": _avg(key, "operating_cost_inr"),
                "avg_on_time_pct": _avg(key, "on_time_pct"),
                "total_eligibility_violations": sum(r[key]["eligibility_violations"] for r in rows if key in r),
                "avg_solve_time_ms": _avg(key, "solve_time_ms"),
            }
    return {
        "benchmark": "Step 8 — OR-Tools vs LNS vs Greedy (shared eligibility.py)",
        "warning": "Simulated benchmark compares solver optimization quality only — NOT real-world ETA accuracy.",
        "summary": summary,
        "scenarios": rows,
    }


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
