"""Pickup-and-delivery VRP batching solver using OR-Tools (primary decision-maker).

Shares the exact same eligibility, cost, and per-vehicle traffic/rain scaling rules
as manual assign and AI/ML fallback via dispatch/eligibility.py.

Accepts an optional precomputed road-time matrix (TomTom live matrix or OSRM table)
indexed over `[riders..., order_pickups..., order_drops...]`. Falls back cleanly to
Haversine estimates when no matrix is provided.
"""
from __future__ import annotations

import math
from typing import Any

from eligibility import (
    check_eligibility,
    get_vehicle_cost_profile,
    scale_travel_time_for_vehicle,
)

try:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2  # type: ignore

    HAS_ORTOOLS = True
except Exception:
    HAS_ORTOOLS = False

ORTOOLS_SOLVER_NAME = "ortools-pdptw-cost-v2"

# Soft delivery SLA targets (minutes from dispatch) per urgency level.
URGENCY_SLA_MINUTES: dict[str, int] = {
    "critical": 25,
    "urgent": 35,
    "high": 45,
    "normal": 60,
    "low": 90,
}

# Soft penalty per minute past SLA (scaled by 100 like INR paise).
SLA_LATENESS_PENALTY_PER_MIN = 350  # INR 3.50/min late
DROPPED_ORDER_PENALTY = 50_000_000  # INR 500,000 (never drop a feasible order)
SERVICE_TIME_MIN = 3  # pickup/drop stop service duration


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _urgency_sla_min(urgency: str | None) -> int:
    return URGENCY_SLA_MINUTES.get(str(urgency or "normal").lower(), 60)


def _valid_road_matrix(road_matrix: dict[str, Any] | None, expected_n: int) -> bool:
    if not road_matrix:
        return False
    d = road_matrix.get("distances_km")
    t = road_matrix.get("durations_min")
    return (
        isinstance(d, list)
        and isinstance(t, list)
        and len(d) == expected_n
        and len(t) == expected_n
        and all(isinstance(row, list) and len(row) == expected_n for row in d)
        and all(isinstance(row, list) and len(row) == expected_n for row in t)
    )


def _route_stop_eligibility_ok(
    rider: dict[str, Any],
    stop_seq: list[dict[str, Any]],
    order_map: dict[str, dict[str, Any]],
    leg_km_min_fn,
) -> bool:
    """Verify stop-by-stop that a rider's route never violates eligibility.py."""
    load_kg = float(rider.get("current_load_kg", 0.0))
    load_vol = float(rider.get("current_load_vol", 0.0))
    current_cod = float(rider.get("current_cod", 0.0))
    hours_used = float(rider.get("hours_used", 0.0))
    prev_ref: tuple[str, str] = ("rider", rider["id"])

    for stop in stop_seq:
        oid = stop["order_id"]
        o = order_map[oid]
        if stop["type"] == "pickup":
            cur_ref = ("pickup", oid)
            _leg_km, leg_min = leg_km_min_fn(prev_ref, cur_ref, rider.get("vehicle_type", "ev_scooter"))
            leg_hours = (leg_min + SERVICE_TIME_MIN) / 60.0
            rider_snap = {**rider, "current_cod": current_cod}
            violations = check_eligibility(rider_snap, o, load_kg, load_vol, hours_used, leg_hours)
            if violations:
                return False
            load_kg += float(o.get("weight_kg", 0.0))
            load_vol += float(o.get("volume_m3", 0.0))
            current_cod += float(o.get("cod_amount", 0.0))
            hours_used += leg_hours
            prev_ref = cur_ref
        else:
            cur_ref = ("drop", oid)
            _leg_km, leg_min = leg_km_min_fn(prev_ref, cur_ref, rider.get("vehicle_type", "ev_scooter"))
            leg_hours = (leg_min + SERVICE_TIME_MIN) / 60.0
            if hours_used + leg_hours > float(rider.get("shift_hours_limit", 8.0)) + 1e-6:
                return False
            load_kg = max(0.0, load_kg - float(o.get("weight_kg", 0.0)))
            load_vol = max(0.0, load_vol - float(o.get("volume_m3", 0.0)))
            hours_used += leg_hours
            prev_ref = cur_ref
    return True


def solve_pickup_delivery_ortools(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
    time_limit_seconds: int = 3,
    time_limit_ms: int | None = None,
    road_matrix: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not HAS_ORTOOLS or not orders or not riders:
        return None

    traffic_factor = max(0.5, float(traffic_factor))
    weather_factor = max(0.5, float(weather_factor))
    orig_num_riders = len(riders)
    orig_num_orders = len(orders)
    expected_n = orig_num_riders + 2 * orig_num_orders
    use_matrix = _valid_road_matrix(road_matrix, expected_n)
    matrix_source = str(road_matrix.get("source", "road-matrix")) if use_matrix and road_matrix else "haversine-fallback"
    matrix_live_traffic = bool(road_matrix.get("includes_live_traffic", False)) if use_matrix and road_matrix else False
    matrix_cache_hit = bool(road_matrix.get("cache_hit", False)) if use_matrix and road_matrix else False

    if use_matrix and road_matrix and matrix_live_traffic and traffic_factor <= 1.0:
        traffic_factor = max(1.0, float(road_matrix.get("avg_traffic_ratio", 1.0)))

    # Map original references -> index in the full matrix (so pre-filtering never shifts indices)
    ref_to_matrix_idx: dict[tuple[str, str], int] = {}
    ref_to_coords: dict[tuple[str, str], tuple[float, float]] = {}
    for ri, r in enumerate(riders):
        ref_to_matrix_idx[("rider", r["id"])] = ri
        ref_to_coords[("rider", r["id"])] = (float(r["lat"]), float(r["lng"]))
    for oi, o in enumerate(orders):
        ref_to_matrix_idx[("pickup", o["id"])] = orig_num_riders + oi
        ref_to_coords[("pickup", o["id"])] = (float(o["pickup_lat"]), float(o["pickup_lng"]))
        ref_to_matrix_idx[("drop", o["id"])] = orig_num_riders + orig_num_orders + oi
        ref_to_coords[("drop", o["id"])] = (float(o["drop_lat"]), float(o["drop_lng"]))

    def _pair_km_and_base_min(ref_a: tuple[str, str], ref_b: tuple[str, str]) -> tuple[float, float]:
        if use_matrix and road_matrix:
            i = ref_to_matrix_idx[ref_a]
            j = ref_to_matrix_idx[ref_b]
            return float(road_matrix["distances_km"][i][j]), float(road_matrix["durations_min"][i][j])
        ca = ref_to_coords[ref_a]
        cb = ref_to_coords[ref_b]
        km = haversine_km(ca[0], ca[1], cb[0], cb[1])
        return km, (km / 28.0) * 60.0

    def _pair_km_and_scaled_min(ref_a: tuple[str, str], ref_b: tuple[str, str], vehicle_type: str) -> tuple[float, float]:
        km, base_min = _pair_km_and_base_min(ref_a, ref_b)
        scaled_min = scale_travel_time_for_vehicle(
            base_min,
            vehicle_type,
            traffic_factor=traffic_factor,
            weather_factor=weather_factor,
            includes_live_traffic=matrix_live_traffic,
        )
        return km, scaled_min

    # Pre-filter orders that have at least one eligible rider (considering existing load/COD/hours)
    eligible_by_order_id: dict[str, list[int]] = {}
    feasible_orders: list[dict[str, Any]] = []
    for o in orders:
        oid = o["id"]
        o_km, o_base_min = _pair_km_and_base_min(("pickup", oid), ("drop", oid))
        elig: list[int] = []
        for ri, r in enumerate(riders):
            p_km, p_base_min = _pair_km_and_base_min(("rider", r["id"]), ("pickup", oid))
            vtype = str(r.get("vehicle_type", "ev_scooter"))
            scaled_min = scale_travel_time_for_vehicle(
                p_base_min + o_base_min,
                vtype,
                traffic_factor=traffic_factor,
                weather_factor=weather_factor,
                includes_live_traffic=matrix_live_traffic,
            )
            min_trip_h = (scaled_min + 2 * SERVICE_TIME_MIN) / 60.0
            if not check_eligibility(
                r,
                o,
                load_kg=float(r.get("current_load_kg", 0.0)),
                load_vol=float(r.get("current_load_vol", 0.0)),
                hours_used=float(r.get("hours_used", 0.0)),
                trip_hours=min_trip_h,
            ):
                elig.append(ri)
        if elig:
            eligible_by_order_id[oid] = elig
            feasible_orders.append(o)

    if not feasible_orders:
        return {
            "solver": ORTOOLS_SOLVER_NAME,
            "matrix_source": matrix_source,
            "matrix_cache_hit": matrix_cache_hit,
            "includes_live_traffic": matrix_live_traffic,
            "assignments": {},
            "routes": {},
            "dropped_order_ids": [o["id"] for o in orders],
        }

    infeasible_ids = [o["id"] for o in orders if o["id"] not in eligible_by_order_id]
    orders = feasible_orders
    num_riders = len(riders)
    num_orders = len(orders)

    node_refs: list[tuple[str, str] | None] = [("rider", r["id"]) for r in riders]
    node_refs += [("pickup", o["id"]) for o in orders]
    node_refs += [("drop", o["id"]) for o in orders]
    depot_idx = len(node_refs)
    node_refs.append(None)

    manager = pywrapcp.RoutingIndexManager(len(node_refs), num_riders, list(range(num_riders)), [depot_idx] * num_riders)
    routing = pywrapcp.RoutingModel(manager)

    def _dist_km_nodes(from_idx: int, to_idx: int) -> float:
        f_node = manager.IndexToNode(from_idx)
        t_node = manager.IndexToNode(to_idx)
        if f_node == depot_idx or t_node == depot_idx:
            return 0.0
        fa = node_refs[f_node]
        tb = node_refs[t_node]
        assert fa is not None and tb is not None
        km, _ = _pair_km_and_base_min(fa, tb)
        return km

    def _make_time_cb(vehicle_type: str):
        def _t_cb(from_idx: int, to_idx: int) -> int:
            f_node = manager.IndexToNode(from_idx)
            t_node = manager.IndexToNode(to_idx)
            if f_node == depot_idx or t_node == depot_idx:
                return 0
            fa = node_refs[f_node]
            tb = node_refs[t_node]
            assert fa is not None and tb is not None
            _, scaled_min = _pair_km_and_scaled_min(fa, tb, vehicle_type)
            svc = SERVICE_TIME_MIN if num_riders <= t_node < depot_idx else 0
            return max(0, int(round(scaled_min)) + svc)
        return _t_cb

    time_cb_indices: list[int] = []
    # Per-vehicle operating cost & vehicle-scaled road-time callbacks
    for ri, rider in enumerate(riders):
        vtype = str(rider.get("vehicle_type", "ev_scooter"))
        prof = get_vehicle_cost_profile(vtype, rider)
        cpk = prof["cost_per_km_inr"]
        cpm = prof["cost_per_min_inr"]

        time_cb_fn = _make_time_cb(vtype)
        t_cb_idx = routing.RegisterTransitCallback(time_cb_fn)
        time_cb_indices.append(t_cb_idx)

        def _make_cost_cb(cost_per_km: float, cost_per_min: float, t_fn):
            def _cb(from_idx: int, to_idx: int) -> int:
                d_km = _dist_km_nodes(from_idx, to_idx)
                t_min = t_fn(from_idx, to_idx)
                return int(round((d_km * cost_per_km + t_min * cost_per_min) * 100))
            return _cb

        cb_idx = routing.RegisterTransitCallback(_make_cost_cb(cpk, cpm, time_cb_fn))
        routing.SetArcCostEvaluatorOfVehicle(cb_idx, ri)
        routing.SetFixedCostOfVehicle(int(round(prof["base_fare_inr"] * 100)), ri)

    # Weight dimension (grams), accounting for pre-existing load_kg
    def weight_demand(from_idx: int) -> int:
        node = manager.IndexToNode(from_idx)
        if num_riders <= node < num_riders + num_orders:
            return int(math.ceil(float(orders[node - num_riders].get("weight_kg", 0.0)) * 1000))
        if num_riders + num_orders <= node < num_riders + 2 * num_orders:
            return -int(math.ceil(float(orders[node - num_riders - num_orders].get("weight_kg", 0.0)) * 1000))
        return 0

    demand_cb = routing.RegisterUnaryTransitCallback(weight_demand)
    weight_caps = [
        max(0, int(math.floor((float(r.get("capacity_kg", 50.0)) - float(r.get("current_load_kg", 0.0))) * 1000)))
        for r in riders
    ]
    routing.AddDimensionWithVehicleCapacity(demand_cb, 0, weight_caps, True, "Weight")

    # Volume dimension (scaled by 10,000), accounting for pre-existing load_vol
    def vol_demand(from_idx: int) -> int:
        node = manager.IndexToNode(from_idx)
        if num_riders <= node < num_riders + num_orders:
            return int(math.ceil(float(orders[node - num_riders].get("volume_m3", 0.0)) * 10_000))
        if num_riders + num_orders <= node < num_riders + 2 * num_orders:
            return -int(math.ceil(float(orders[node - num_riders - num_orders].get("volume_m3", 0.0)) * 10_000))
        return 0

    vol_cb = routing.RegisterUnaryTransitCallback(vol_demand)
    vol_caps = [
        max(0, int(math.floor((float(r.get("capacity_vol", 1.0)) - float(r.get("current_load_vol", 0.0))) * 10_000)))
        for r in riders
    ]
    routing.AddDimensionWithVehicleCapacity(vol_cb, 0, vol_caps, True, "Volume")

    # COD cap dimension (paise scaled by 100)
    def cod_demand(from_idx: int) -> int:
        node = manager.IndexToNode(from_idx)
        if num_riders <= node < num_riders + num_orders:
            cod_val = float(orders[node - num_riders].get("cod_amount", 0.0))
            return int(math.ceil(cod_val * 100)) if cod_val > 0 else 0
        return 0

    cod_cb = routing.RegisterUnaryTransitCallback(cod_demand)
    cod_caps = [
        max(0, int(math.floor((float(r.get("cod_cap", 10000.0)) - float(r.get("current_cod", 0.0))) * 100)))
        for r in riders
    ]
    routing.AddDimensionWithVehicleCapacity(cod_cb, 0, cod_caps, True, "COD")

    # Per-vehicle Time / Shift-limit dimension (minutes) scaled by vehicle traffic & rain sensitivity
    shift_caps_min = [
        max(0, int(math.floor((float(r.get("shift_hours_limit", 8.0)) - float(r.get("hours_used", 0.0))) * 60.0)))
        for r in riders
    ]
    max_shift_cap = max(shift_caps_min) if shift_caps_min else 0
    routing.AddDimensionWithVehicleTransits(time_cb_indices, 0, max_shift_cap, True, "Time")
    time_dim = routing.GetDimensionOrDie("Time")
    for ri, cap_min in enumerate(shift_caps_min):
        time_dim.CumulVar(routing.End(ri)).SetMax(cap_min)

    for oi, order in enumerate(orders):
        p_idx = manager.NodeToIndex(num_riders + oi)
        d_idx = manager.NodeToIndex(num_riders + num_orders + oi)
        routing.AddPickupAndDelivery(p_idx, d_idx)
        routing.solver().Add(routing.VehicleVar(p_idx) == routing.VehicleVar(d_idx))
        routing.solver().Add(time_dim.CumulVar(p_idx) <= time_dim.CumulVar(d_idx))
        routing.AddDisjunction([p_idx], DROPPED_ORDER_PENALTY)
        routing.AddDisjunction([d_idx], DROPPED_ORDER_PENALTY)

        sla_min = _urgency_sla_min(order.get("urgency"))
        time_dim.SetCumulVarSoftUpperBound(d_idx, sla_min, SLA_LATENESS_PENALTY_PER_MIN)

        eligible_vehicles = eligible_by_order_id[order["id"]]
        allowed_values = list(eligible_vehicles) + [-1]
        routing.VehicleVar(p_idx).SetValues(allowed_values)
        routing.VehicleVar(d_idx).SetValues(allowed_values)

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    if time_limit_ms is not None:
        params.time_limit.FromMilliseconds(max(1, int(time_limit_ms)))
    else:
        params.time_limit.seconds = time_limit_seconds

    solution = routing.SolveWithParameters(params)
    if solution is None:
        return None

    routes: dict[str, list[dict[str, Any]]] = {}
    order_assignment: dict[str, dict[str, Any]] = {}
    order_map = {o["id"]: o for o in orders}

    for ri, rider in enumerate(riders):
        idx = routing.Start(ri)
        stop_seq: list[dict[str, Any]] = []
        route_dist_km = 0.0
        drop_eta_min: dict[str, int] = {}
        while not routing.IsEnd(idx):
            node = manager.IndexToNode(idx)
            if num_riders <= node < num_riders + num_orders:
                oi = node - num_riders
                oid = orders[oi]["id"]
                stop_seq.append({"type": "pickup", "order_id": oid})
                order_assignment[oid] = {
                    "rider_id": rider["id"],
                    "rider_name": rider.get("name", rider["id"]),
                    "stop_order": len(stop_seq),
                }
            elif num_riders + num_orders <= node < num_riders + 2 * num_orders:
                oi = node - num_riders - num_orders
                oid = orders[oi]["id"]
                stop_seq.append({"type": "drop", "order_id": oid})
                drop_eta_min[oid] = int(solution.Value(time_dim.CumulVar(idx)))
            next_idx = solution.Value(routing.NextVar(idx))
            route_dist_km += _dist_km_nodes(idx, next_idx)
            idx = next_idx

        if stop_seq:
            if not _route_stop_eligibility_ok(rider, stop_seq, order_map, _pair_km_and_scaled_min):
                for s in stop_seq:
                    order_assignment.pop(s["order_id"], None)
                continue

            routes[rider["id"]] = stop_seq
            batched_count = sum(1 for x in stop_seq if x["type"] == "pickup")
            for s in stop_seq:
                if s["type"] == "pickup":
                    oid = s["order_id"]
                    eta_m = max(5, drop_eta_min.get(oid, int(round((route_dist_km / 24.0) * 60.0 + 5))))
                    order_assignment[oid]["batched_orders"] = batched_count
                    order_assignment[oid]["route_km"] = round(route_dist_km, 2)
                    order_assignment[oid]["route_eta_min"] = eta_m
                    order_assignment[oid]["sla_min"] = _urgency_sla_min(order_map[oid].get("urgency"))
                    order_assignment[oid]["stop_sequence"] = stop_seq

    dropped_ids = infeasible_ids + [o["id"] for o in orders if o["id"] not in order_assignment]
    return {
        "solver": ORTOOLS_SOLVER_NAME,
        "matrix_source": matrix_source,
        "matrix_cache_hit": matrix_cache_hit,
        "includes_live_traffic": matrix_live_traffic,
        "assignments": order_assignment,
        "routes": routes,
        "dropped_order_ids": dropped_ids,
    }
