"""Pickup-and-Delivery VRP batching solver using OR-Tools when available.

Enforces hard constraints (capacity, cold-chain, fragile trust, COD cap, shift
limits, pickup-before-drop precedence, same-vehicle assignment) and minimizes
total travel/time cost. Used by dispatch/engine.py so nearby same-direction
orders can be batched onto a single rider (e.g. pickup1 -> pickup2 -> drop2 -> drop1).
"""
from __future__ import annotations

import math
from typing import Any

try:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2  # type: ignore

    HAS_ORTOOLS = True
except Exception:
    HAS_ORTOOLS = False


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _is_pair_eligible(rider: dict[str, Any], order: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if not rider.get("on_shift", False):
        reasons.append("Rider is off shift")
    if order.get("temp_control") and not rider.get("cold_chain", False):
        reasons.append("No cold storage")
    if order.get("fragile") and float(rider.get("trust_score", 0.0)) < 0.75:
        reasons.append("Trust score below 0.75 for fragile order")
    if float(order.get("weight_kg", 0.0)) > float(rider.get("capacity_kg", 50.0)):
        reasons.append("Too heavy for vehicle capacity")
    if float(order.get("volume_m3", 0.0)) > float(rider.get("capacity_vol", 1.0)):
        reasons.append("Exceeds vehicle volume capacity")
    cod = float(order.get("cod_amount", 0.0))
    if cod > 0 and float(rider.get("current_cod", 0.0)) + cod > float(rider.get("cod_cap", 0.0)):
        reasons.append("COD cap reached")
    return reasons


def solve_pickup_delivery_ortools(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
    time_limit_seconds: int = 3,
) -> dict[str, Any] | None:
    """Solve joint pickup-and-delivery batching with OR-Tools.

    Returns None when OR-Tools is not installed in the current runtime so
    dispatch/engine.py can fall back cleanly to the ML-ranked batching solver.
    """
    if not HAS_ORTOOLS or not orders or not riders:
        return None

    avg_speed_kmh = max(8.0, 28.0 / (max(0.5, traffic_factor) * max(0.5, weather_factor)))
    num_riders = len(riders)
    num_orders = len(orders)

    # Nodes: [0..R-1] rider starts, [R..R+O-1] pickups, [R+O..R+2O-1] drops, [R+2O] virtual end depot
    nodes: list[tuple[float, float]] = [(float(r["lat"]), float(r["lng"])) for r in riders]
    nodes += [(float(o["pickup_lat"]), float(o["pickup_lng"])) for o in orders]
    nodes += [(float(o["drop_lat"]), float(o["drop_lng"])) for o in orders]
    depot_idx = len(nodes)
    nodes.append((0.0, 0.0))

    starts = list(range(num_riders))
    ends = [depot_idx] * num_riders

    manager = pywrapcp.RoutingIndexManager(len(nodes), num_riders, starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    def dist_meters(from_idx: int, to_idx: int) -> int:
        f_node = manager.IndexToNode(from_idx)
        t_node = manager.IndexToNode(to_idx)
        if f_node == depot_idx or t_node == depot_idx:
            return 0
        return int(round(haversine_km(nodes[f_node][0], nodes[f_node][1], nodes[t_node][0], nodes[t_node][1]) * 1000))

    transit_cb = routing.RegisterTransitCallback(dist_meters)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_cb)

    # Weight capacity dimension (grams)
    def weight_demand(from_idx: int) -> int:
        node = manager.IndexToNode(from_idx)
        if num_riders <= node < num_riders + num_orders:
            return int(round(float(orders[node - num_riders].get("weight_kg", 1.0)) * 1000))
        if num_riders + num_orders <= node < num_riders + 2 * num_orders:
            return -int(round(float(orders[node - num_riders - num_orders].get("weight_kg", 1.0)) * 1000))
        return 0

    demand_cb = routing.RegisterUnaryTransitCallback(weight_demand)
    vehicle_caps = [int(round(float(r.get("capacity_kg", 50.0)) * 1000)) for r in riders]
    routing.AddDimensionWithVehicleCapacity(demand_cb, 0, vehicle_caps, True, "Weight")

    # COD cap dimension (cumulative cash collected along shift)
    def cod_demand(from_idx: int) -> int:
        node = manager.IndexToNode(from_idx)
        if num_riders + num_orders <= node < num_riders + 2 * num_orders:
            return int(round(float(orders[node - num_riders - num_orders].get("cod_amount", 0.0))))
        return 0

    cod_cb = routing.RegisterUnaryTransitCallback(cod_demand)
    cod_caps = [max(0, int(round(float(r.get("cod_cap", 10000.0)) - float(r.get("current_cod", 0.0))))) for r in riders]
    routing.AddDimensionWithVehicleCapacity(cod_cb, 0, cod_caps, True, "COD")

    # Pickup & delivery pairs + hard eligibility filtering + allow dropping infeasible orders
    dropped_penalty = 1_000_000
    for oi, order in enumerate(orders):
        p_node = num_riders + oi
        d_node = num_riders + num_orders + oi
        p_idx = manager.NodeToIndex(p_node)
        d_idx = manager.NodeToIndex(d_node)
        routing.AddPickupAndDelivery(p_idx, d_idx)
        routing.solver().Add(routing.VehicleVar(p_idx) == routing.VehicleVar(d_idx))
        routing.solver().Add(routing.NextVar(p_idx) != d_idx - 1000000)  # no-op anchor
        routing.AddDisjunction([p_idx], dropped_penalty)
        routing.AddDisjunction([d_idx], dropped_penalty)

        eligible_vehicles = [ri for ri, r in enumerate(riders) if not _is_pair_eligible(r, order)]
        if eligible_vehicles:
            routing.SetAllowedVehiclesForIndex(eligible_vehicles, p_idx)
            routing.SetAllowedVehiclesForIndex(eligible_vehicles, d_idx)
        else:
            routing.SetAllowedVehiclesForIndex([], p_idx)
            routing.SetAllowedVehiclesForIndex([], d_idx)

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = time_limit_seconds

    solution = routing.SolveWithParameters(params)
    if solution is None:
        return None

    routes: dict[str, list[dict[str, Any]]] = {}
    order_assignment: dict[str, dict[str, Any]] = {}

    for ri, rider in enumerate(riders):
        idx = routing.Start(ri)
        stop_seq: list[dict[str, Any]] = []
        route_dist_m = 0
        while not routing.IsEnd(idx):
            node = manager.IndexToNode(idx)
            if num_riders <= node < num_riders + num_orders:
                oi = node - num_riders
                stop_seq.append({"type": "pickup", "order_id": orders[oi]["id"]})
                order_assignment[orders[oi]["id"]] = {
                    "rider_id": rider["id"],
                    "rider_name": rider.get("name", rider["id"]),
                    "stop_order": len(stop_seq),
                }
            elif num_riders + num_orders <= node < num_riders + 2 * num_orders:
                oi = node - num_riders - num_orders
                stop_seq.append({"type": "drop", "order_id": orders[oi]["id"]})
            next_idx = solution.Value(routing.NextVar(idx))
            route_dist_m += dist_meters(idx, next_idx)
            idx = next_idx

        if stop_seq:
            routes[rider["id"]] = stop_seq
            for s in stop_seq:
                if s["type"] == "pickup":
                    oi_id = s["order_id"]
                    order_assignment[oi_id]["batched_orders"] = sum(1 for x in stop_seq if x["type"] == "pickup")
                    order_assignment[oi_id]["route_km"] = round(route_dist_m / 1000.0, 2)
                    order_assignment[oi_id]["route_eta_min"] = max(5, int(round((route_dist_m / 1000.0 / avg_speed_kmh) * 60.0 + 5)))
                    order_assignment[oi_id]["stop_sequence"] = stop_seq

    return {"solver": "ortools-pdptw-v1", "assignments": order_assignment, "routes": routes}
