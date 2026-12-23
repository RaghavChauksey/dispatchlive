"""Comprehensive OR-Tools solver tests (runs on Python 3.12 CI / .venv312).

Covers:
1. Three nearby orders batched on one rider, not three.
2. OR-Tools beats greedy fallback on operating cost AND on-time % on the same simulated orders.
3. Property test over 2,000 random scenarios: zero eligibility.py violations in EVERY mode.
4. Bulky, narrow-lane, and cumulative COD-cap rules enforced directly inside OR-Tools.
5. Explicit solver_used labelling (no silent greedy fallback when OR-Tools drops orders).
"""
from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Any

DISPATCH_DIR = str(Path(__file__).resolve().parents[1])
if DISPATCH_DIR not in sys.path:
    sys.path.insert(0, DISPATCH_DIR)

from eligibility import check_eligibility, get_vehicle_cost_profile, scale_travel_time_for_vehicle
from engine import solve_dispatch
from ortools_solver import (
    HAS_ORTOOLS,
    ORTOOLS_SOLVER_NAME,
    SERVICE_TIME_MIN,
    URGENCY_SLA_MINUTES,
    haversine_km,
    solve_pickup_delivery_ortools,
)


def _rider(
    rid: str,
    vtype: str = "ev_scooter",
    cap_kg: float = 50.0,
    cap_vol: float = 2.0,
    cold: bool = False,
    trust: float = 0.95,
    cod_cap: float = 10000.0,
    current_cod: float = 0.0,
    shift_limit: float = 8.0,
    hours_used: float = 0.0,
    load_kg: float = 0.0,
    load_vol: float = 0.0,
    on_shift: bool = True,
    lat: float = 12.9716,
    lng: float = 77.5946,
) -> dict[str, Any]:
    return {
        "id": rid,
        "name": rid,
        "vehicle_type": vtype,
        "lat": lat,
        "lng": lng,
        "on_shift": on_shift,
        "capacity_kg": cap_kg,
        "capacity_vol": cap_vol,
        "cold_chain": cold,
        "trust_score": trust,
        "cod_cap": cod_cap,
        "current_cod": current_cod,
        "shift_hours_limit": shift_limit,
        "hours_used": hours_used,
        "current_load_kg": load_kg,
        "current_load_vol": load_vol,
    }


def _order(
    oid: str,
    plat: float = 12.9716,
    plng: float = 77.5946,
    dlat: float = 12.9800,
    dlng: float = 77.6100,
    weight: float = 1.0,
    vol: float = 0.05,
    cold: bool = False,
    fragile: bool = False,
    bulky: bool = False,
    narrow: bool = False,
    urgency: str = "normal",
    cod: float = 0.0,
) -> dict[str, Any]:
    return {
        "id": oid,
        "pickup_lat": plat,
        "pickup_lng": plng,
        "drop_lat": dlat,
        "drop_lng": dlng,
        "weight_kg": weight,
        "volume_m3": vol,
        "fragile": fragile,
        "temp_control": cold,
        "is_bulky": bulky,
        "narrow_lane": narrow,
        "urgency": urgency,
        "cod_amount": cod,
    }


def _evaluate_route_metrics(
    riders: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    routes: dict[str, list[dict[str, Any]]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
) -> tuple[float, float, int]:
    """Simulate exact operating cost (INR), on-time %, and assigned count from stop sequences."""
    rider_map = {r["id"]: r for r in riders}
    order_map = {o["id"]: o for o in orders}
    avg_speed_kmh = max(8.0, 28.0 / (traffic_factor * weather_factor))

    total_cost = 0.0
    on_time = 0
    delivered = 0

    for rid, stops in routes.items():
        if not stops:
            continue
        r = rider_map[rid]
        prof = get_vehicle_cost_profile(r["vehicle_type"], r)
        route_cost = prof["base_fare_inr"]
        cur_lat, cur_lng = float(r["lat"]), float(r["lng"])
        elapsed_min = 0.0

        for s in stops:
            o = order_map[s["order_id"]]
            tlat = float(o["pickup_lat"] if s["type"] == "pickup" else o["drop_lat"])
            tlng = float(o["pickup_lng"] if s["type"] == "pickup" else o["drop_lng"])
            leg_km = haversine_km(cur_lat, cur_lng, tlat, tlng)
            leg_min = (leg_km / avg_speed_kmh) * 60.0 + SERVICE_TIME_MIN
            route_cost += leg_km * prof["cost_per_km_inr"] + leg_min * prof["cost_per_min_inr"]
            elapsed_min += leg_min
            cur_lat, cur_lng = tlat, tlng
            if s["type"] == "drop":
                delivered += 1
                sla = URGENCY_SLA_MINUTES.get(str(o.get("urgency", "normal")).lower(), 60)
                if elapsed_min <= sla:
                    on_time += 1
        total_cost += route_cost

    on_time_pct = (on_time / delivered * 100.0) if delivered else 0.0
    return round(total_cost, 2), round(on_time_pct, 2), delivered


def _verify_route_stop_by_stop(
    riders: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    routes: dict[str, list[dict[str, Any]]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
) -> None:
    """Assert zero eligibility.py violations across every stop in every route."""
    rider_map = {r["id"]: r for r in riders}
    order_map = {o["id"]: o for o in orders}
    avg_speed_kmh = max(8.0, 28.0 / (traffic_factor * weather_factor))
    seen_pickups: set[str] = set()
    seen_drops: set[str] = set()

    for rid, stops in routes.items():
        r = rider_map[rid]
        load_kg = float(r.get("current_load_kg", 0.0))
        load_vol = float(r.get("current_load_vol", 0.0))
        cur_cod = float(r.get("current_cod", 0.0))
        hours_used = float(r.get("hours_used", 0.0))
        cur_lat, cur_lng = float(r["lat"]), float(r["lng"])
        picked_here: set[str] = set()

        for s in stops:
            oid = s["order_id"]
            o = order_map[oid]
            if s["type"] == "pickup":
                assert oid not in seen_pickups, f"Duplicate pickup for {oid}"
                seen_pickups.add(oid)
                picked_here.add(oid)
                leg_km = haversine_km(cur_lat, cur_lng, float(o["pickup_lat"]), float(o["pickup_lng"]))
                leg_h = (leg_km / avg_speed_kmh) + (SERVICE_TIME_MIN / 60.0)
                violations = check_eligibility({**r, "current_cod": cur_cod}, o, load_kg, load_vol, hours_used, leg_h)
                assert violations == [], f"Stop violation on {rid}/{oid}: {violations}"
                load_kg += float(o["weight_kg"])
                load_vol += float(o["volume_m3"])
                cur_cod += float(o["cod_amount"])
                hours_used += leg_h
                cur_lat, cur_lng = float(o["pickup_lat"]), float(o["pickup_lng"])
            else:
                assert oid in picked_here, f"Drop before pickup for {oid} on {rid}"
                assert oid not in seen_drops, f"Duplicate drop for {oid}"
                seen_drops.add(oid)
                leg_km = haversine_km(cur_lat, cur_lng, float(o["drop_lat"]), float(o["drop_lng"]))
                leg_h = (leg_km / avg_speed_kmh) + (SERVICE_TIME_MIN / 60.0)
                assert hours_used + leg_h <= float(r["shift_hours_limit"]) + 1e-6, (
                    f"Shift exceeded on {rid}: {hours_used + leg_h:.2f} > {r['shift_hours_limit']}"
                )
                load_kg = max(0.0, load_kg - float(o["weight_kg"]))
                load_vol = max(0.0, load_vol - float(o["volume_m3"]))
                hours_used += leg_h
                cur_lat, cur_lng = float(o["drop_lat"]), float(o["drop_lng"])


def test_ortools_is_installed_in_py312_env():
    assert HAS_ORTOOLS is True, "Run solver tests in Python 3.12 with ortools installed"


def test_ortools_batches_three_nearby_orders_on_one_rider():
    riders = [
        _rider("r_near", lat=12.9716, lng=77.5946),
        _rider("r_far1", lat=13.0200, lng=77.6500),
        _rider("r_far2", lat=12.9100, lng=77.5200),
    ]
    orders = [
        _order("o1", 12.9718, 77.5948, 12.9802, 77.6102),
        _order("o2", 12.9720, 77.5950, 12.9805, 77.6105),
        _order("o3", 12.9722, 77.5952, 12.9808, 77.6108),
    ]
    res = solve_pickup_delivery_ortools(orders, riders)
    assert res is not None
    assert res["solver"] == ORTOOLS_SOLVER_NAME
    assert len(res["assignments"]) == 3
    assigned_riders = {a["rider_id"] for a in res["assignments"].values()}
    assert assigned_riders == {"r_near"}, f"Expected all 3 nearby orders batched on r_near, got {assigned_riders}"
    _verify_route_stop_by_stop(riders, orders, res["routes"])


def test_ortools_beats_greedy_on_cost_and_ontime_pct():
    # Fleet: one cheap nearby EV scooter (can batch 3 nearby orders easily),
    # one mid-range motorbike slightly closer to an urgent far drop, and a pricey van.
    riders = [
        _rider("ev_hub", vtype="ev_scooter", cap_kg=35.0, lat=12.9716, lng=77.5946),
        _rider("bike_east", vtype="motorbike", cap_kg=25.0, lat=12.9780, lng=77.6280),
        _rider("ev_south", vtype="ev_scooter", cap_kg=30.0, lat=12.9500, lng=77.5900),
        _rider("van_west", vtype="van", cap_kg=400.0, cold=True, lat=12.9720, lng=77.5880),
    ]
    # 6 simulated orders:
    # - 3 tight-cluster normal orders near hub heading NE (ideal for batching on ev_hub)
    # - 2 critical orders near east bike (tight 25 min SLA)
    # - 1 cold-chain order near west van (must use van)
    orders = [
        _order("c1", 12.9718, 77.5948, 12.9850, 77.6050, weight=1.5, urgency="normal"),
        _order("c2", 12.9721, 77.5951, 12.9858, 77.6060, weight=1.5, urgency="normal"),
        _order("c3", 12.9724, 77.5954, 12.9862, 77.6065, weight=1.5, urgency="normal"),
        _order("u1", 12.9782, 77.6282, 12.9860, 77.6340, weight=1.0, urgency="critical"),
        _order("u2", 12.9785, 77.6285, 12.9865, 77.6345, weight=1.0, urgency="critical"),
        _order("cold1", 12.9722, 77.5882, 12.9820, 77.5920, weight=5.0, cold=True, urgency="urgent"),
    ]

    # OR-Tools primary solution
    ot_res = solve_dispatch(orders, riders, traffic_factor=1.3, weather_factor=1.1)
    assert ot_res["solver_used"] == ORTOOLS_SOLVER_NAME
    assert ot_res["fallback_reason"] is None
    ot_cost, ot_ontime, ot_count = _evaluate_route_metrics(riders, orders, ot_res["routes"], 1.3, 1.1)

    # Greedy fallback solution (build sequential P->D->P->D route per rider in assignment order)
    gr_res = solve_dispatch(orders, riders, traffic_factor=1.3, weather_factor=1.1, force_greedy=True)
    assert gr_res["solver_used"].startswith("greedy-fallback-")
    assert gr_res["fallback_reason"] == "greedy_forced_for_comparison"
    gr_routes: dict[str, list[dict[str, Any]]] = {}
    for s in gr_res["suggestions"]:
        gr_routes.setdefault(s["rider_id"], []).extend(
            [{"type": "pickup", "order_id": s["order_id"]}, {"type": "drop", "order_id": s["order_id"]}]
        )
    gr_cost, gr_ontime, gr_count = _evaluate_route_metrics(riders, orders, gr_routes, 1.3, 1.1)

    assert ot_count == len(orders)
    assert gr_count == len(orders)
    assert ot_cost < gr_cost, f"Expected OR-Tools cost ₹{ot_cost} < greedy cost ₹{gr_cost}"
    assert ot_ontime >= gr_ontime, f"Expected OR-Tools on-time {ot_ontime}% >= greedy {gr_ontime}%"

    # Additionally test a tight-batching SLA scenario where OR-Tools achieves STRICTLY higher on-time %
    # (greedy sequences P1->D1->P2->D2 back-and-forth, blowing the second critical SLA).
    tight_riders = [_rider("solo", vtype="ev_scooter", cap_kg=30.0, lat=12.9700, lng=77.5900)]
    tight_orders = [
        _order("t1", 12.9705, 77.5905, 12.9900, 77.6100, weight=1.0, urgency="critical"),
        _order("t2", 12.9707, 77.5907, 12.9905, 77.6105, weight=1.0, urgency="critical"),
    ]
    ot_tight = solve_dispatch(tight_orders, tight_riders, traffic_factor=1.2, weather_factor=1.0)
    gr_tight = solve_dispatch(tight_orders, tight_riders, traffic_factor=1.2, weather_factor=1.0, force_greedy=True)
    gr_tight_routes: dict[str, list[dict[str, Any]]] = {}
    for s in gr_tight["suggestions"]:
        gr_tight_routes.setdefault(s["rider_id"], []).extend(
            [{"type": "pickup", "order_id": s["order_id"]}, {"type": "drop", "order_id": s["order_id"]}]
        )
    ot_tc, ot_to, _ = _evaluate_route_metrics(tight_riders, tight_orders, ot_tight["routes"], 1.2, 1.0)
    gr_tc, gr_to, _ = _evaluate_route_metrics(tight_riders, tight_orders, gr_tight_routes, 1.2, 1.0)
    assert ot_tc < gr_tc, f"Expected batched OR-Tools cost ₹{ot_tc} < greedy P1->D1->P2->D2 ₹{gr_tc}"
    assert ot_to > gr_to, f"Expected batched OR-Tools on-time {ot_to}% > greedy {gr_to}%"


def test_ortools_enforces_bulky_narrow_lane_and_cod_cap():
    riders = [
        _rider("ev", vtype="ev_scooter", cap_kg=30.0, cod_cap=1000.0, current_cod=900.0),
        _rider("tempo", vtype="tempo", cap_kg=450.0, cod_cap=10000.0, current_cod=0.0),
    ]
    orders = [
        _order("o_bulky", weight=20.0, bulky=True),
        _order("o_narrow", weight=2.0, narrow=True, cod=0.0),
        _order("o_cod", weight=2.0, cod=500.0),
    ]
    # Direct OR-Tools solver test
    raw = solve_pickup_delivery_ortools(orders, riders)
    assert raw is not None
    assert raw["assignments"]["o_bulky"]["rider_id"] == "tempo"
    assert raw["assignments"]["o_narrow"]["rider_id"] == "ev"
    assert raw["assignments"]["o_cod"]["rider_id"] == "tempo"
    _verify_route_stop_by_stop(riders, orders, raw["routes"])

    # Full engine test
    res = solve_dispatch(orders, riders)
    assert res["ortools_available"] is True
    assert res["solver_used"] == ORTOOLS_SOLVER_NAME
    by_order = {s["order_id"]: s for s in res["suggestions"]}
    assert by_order["o_bulky"]["rider_id"] == "tempo"
    assert by_order["o_narrow"]["rider_id"] == "ev"
    assert by_order["o_cod"]["rider_id"] == "tempo"

    # Cumulative COD cap inside OR-Tools: two ₹600 orders individually fit ₹1000 remaining cap,
    # together ₹1200 exceeds it -> only ONE may be assigned, the other is NOT silently forced by greedy!
    single_cod_rider = [_rider("cod_r", vtype="ev_scooter", cap_kg=30.0, cod_cap=1000.0, current_cod=0.0)]
    two_cod_orders = [
        _order("cod_a", weight=1.0, cod=600.0),
        _order("cod_b", weight=1.0, cod=600.0),
    ]
    cum_res = solve_dispatch(two_cod_orders, single_cod_rider)
    assert cum_res["solver_used"] == ORTOOLS_SOLVER_NAME
    assert len(cum_res["suggestions"]) == 1, "OR-Tools must assign only 1 of 2 COD orders when combined exceeds cap"
    assert len(cum_res["unassigned"]) == 1, "Dropped COD order must stay unassigned (no silent greedy override)"
    assert cum_res["unassigned"][0]["solver_used"] == ORTOOLS_SOLVER_NAME


def test_property_2000_random_scenarios_zero_eligibility_violations(monkeypatch):
    """Fuzz 2,000 random scenarios (1,000 OR-Tools + 1,000 greedy fallback) against eligibility.py."""
    import engine as engine_mod

    rng = random.Random(42)
    vtypes = ["bicycle", "ev_scooter", "cargo_bike", "bike", "motorbike", "car", "tempo", "tata_ace", "mini_truck", "van", "refrigerated_van"]
    urgencies = ["low", "normal", "high", "urgent", "critical"]

    for scenario_idx in range(1000):
        n_riders = rng.randint(1, 4)
        n_orders = rng.randint(1, 4)
        traffic = rng.choice([0.9, 1.0, 1.3, 1.6])
        weather = rng.choice([1.0, 1.2])

        riders = []
        for i in range(n_riders):
            vt = rng.choice(vtypes)
            is_big = vt in {"tempo", "tata_ace", "mini_truck", "van", "refrigerated_van"}
            cap_kg = rng.uniform(80.0, 600.0) if is_big else rng.uniform(10.0, 40.0)
            cap_vol = rng.uniform(1.5, 6.0) if is_big else rng.uniform(0.15, 0.8)
            cod_cap = rng.choice([0.0, 500.0, 1500.0, 5000.0, 10000.0])
            riders.append(
                _rider(
                    f"r{i}",
                    vtype=vt,
                    cap_kg=round(cap_kg, 1),
                    cap_vol=round(cap_vol, 2),
                    cold=(vt == "refrigerated_van") or rng.random() < 0.25,
                    trust=round(rng.uniform(0.4, 1.0), 2),
                    cod_cap=cod_cap,
                    current_cod=round(rng.uniform(0.0, cod_cap), 1) if cod_cap > 0 else 0.0,
                    shift_limit=round(rng.uniform(2.0, 10.0), 1),
                    hours_used=round(rng.uniform(0.0, 4.0), 1),
                    load_kg=round(rng.uniform(0.0, cap_kg * 0.4), 1),
                    load_vol=round(rng.uniform(0.0, cap_vol * 0.4), 2),
                    on_shift=rng.random() < 0.85,
                    lat=12.95 + rng.uniform(0, 0.06),
                    lng=77.56 + rng.uniform(0, 0.08),
                )
            )

        orders = []
        for j in range(n_orders):
            orders.append(
                _order(
                    f"o{j}",
                    plat=12.95 + rng.uniform(0, 0.06),
                    plng=77.56 + rng.uniform(0, 0.08),
                    dlat=12.95 + rng.uniform(0, 0.06),
                    dlng=77.56 + rng.uniform(0, 0.08),
                    weight=round(rng.uniform(0.5, 120.0), 1),
                    vol=round(rng.uniform(0.02, 2.5), 2),
                    cold=rng.random() < 0.25,
                    fragile=rng.random() < 0.3,
                    bulky=rng.random() < 0.25,
                    narrow=rng.random() < 0.25,
                    urgency=rng.choice(urgencies),
                    cod=round(rng.choice([0.0, 0.0, 200.0, 800.0, 2500.0, 6000.0]), 1),
                )
            )

        # Mode 1: OR-Tools primary (real GLS solver with 15 ms cap per scenario -> ~15 s for 1,000 solves)
        ot_res = solve_pickup_delivery_ortools(orders, riders, traffic, weather, time_limit_ms=15)
        if ot_res is not None:
            _verify_route_stop_by_stop(riders, orders, ot_res["routes"], traffic, weather)

        # Mode 2: Greedy fallback (first 50 run real ML model, rest heuristic scorer to keep CI fast)
        if scenario_idx == 50:
            monkeypatch.setattr(engine_mod, "_load_model", lambda: (None, {}))
        gr_res = solve_dispatch(orders, riders, traffic, weather, force_greedy=True)
        assert gr_res["solver_used"].startswith("greedy-fallback-"), f"Scenario {scenario_idx}: bad fallback label"
        gr_routes: dict[str, list[dict[str, Any]]] = {}
        for s in gr_res["suggestions"]:
            gr_routes.setdefault(s["rider_id"], []).extend(
                [{"type": "pickup", "order_id": s["order_id"]}, {"type": "drop", "order_id": s["order_id"]}]
            )
        _verify_route_stop_by_stop(riders, orders, gr_routes, traffic, weather)


def test_vehicle_traffic_and_rain_scaling():
    # In heavy traffic (2.2x) with clear weather, bikes lose FAR less time than vans/cars.
    bike_traffic = scale_travel_time_for_vehicle(20.0, "motorbike", traffic_factor=2.2, weather_factor=1.0)
    car_traffic = scale_travel_time_for_vehicle(20.0, "car", traffic_factor=2.2, weather_factor=1.0)
    van_traffic = scale_travel_time_for_vehicle(20.0, "van", traffic_factor=2.2, weather_factor=1.0)
    assert bike_traffic < car_traffic < van_traffic, (bike_traffic, car_traffic, van_traffic)

    # In heavy rain (1.5x) with no traffic, enclosed van suffers a smaller % penalty than open bike.
    bike_clear = scale_travel_time_for_vehicle(20.0, "motorbike", traffic_factor=1.0, weather_factor=1.0)
    bike_rain = scale_travel_time_for_vehicle(20.0, "motorbike", traffic_factor=1.0, weather_factor=1.5)
    van_clear = scale_travel_time_for_vehicle(20.0, "van", traffic_factor=1.0, weather_factor=1.0)
    van_rain = scale_travel_time_for_vehicle(20.0, "van", traffic_factor=1.0, weather_factor=1.5)
    assert (bike_rain / bike_clear) > (van_rain / van_clear)

    # When matrix already contains live car traffic (includes_live_traffic=True),
    # car stays at baseline (20 min), while bike is FASTER than car instead of double-counting!
    car_live = scale_travel_time_for_vehicle(20.0, "car", traffic_factor=2.0, weather_factor=1.0, includes_live_traffic=True)
    bike_live = scale_travel_time_for_vehicle(20.0, "motorbike", traffic_factor=2.0, weather_factor=1.0, includes_live_traffic=True)
    assert abs(car_live - 20.0) < 0.05
    assert bike_live < car_live


def test_ortools_uses_road_time_matrix_over_haversine():
    # Two identical EV scooters equidistant by straight line from pickup.
    riders = [
        _rider("r_detour", vtype="ev_scooter", lat=12.9716, lng=77.5900),
        _rider("r_direct", vtype="ev_scooter", lat=12.9716, lng=77.6000),
    ]
    orders = [
        _order("o1", plat=12.9716, plng=77.5950, dlat=12.9800, dlng=77.5950, urgency="critical"),
    ]
    # Node order: [r_detour (0), r_direct (1), pickup (2), drop (3)]
    # Make r_detour suffer a river/flyover detour (14 km, 38 min) vs r_direct (1.2 km, 4 min).
    road_matrix = {
        "source": "osrm-table",
        "includes_live_traffic": False,
        "cache_hit": True,
        "distances_km": [
            [0.0, 2.0, 14.0, 15.0],
            [2.0, 0.0, 1.2, 3.0],
            [14.0, 1.2, 0.0, 2.1],
            [15.0, 3.0, 2.1, 0.0],
        ],
        "durations_min": [
            [0.0, 6.0, 38.0, 42.0],
            [6.0, 0.0, 4.0, 10.0],
            [38.0, 4.0, 0.0, 6.0],
            [42.0, 10.0, 6.0, 0.0],
        ],
    }
    res = solve_dispatch(orders, riders, traffic_factor=1.5, weather_factor=1.0, road_matrix=road_matrix)
    assert res["solver_used"] == ORTOOLS_SOLVER_NAME
    assert res["matrix_source"] == "osrm-table"
    assert res["matrix_cache_hit"] is True
    assert res["suggestions"][0]["rider_id"] == "r_direct"
    assert res["suggestions"][0]["traffic_snapshot"]["source"] == "osrm-table"
    assert res["suggestions"][0]["route_summary"]["matrix_source"] == "osrm-table"
    # Verify rider travel distance comes from road matrix (1.2 + 2.1 = 3.3 km), NOT haversine (~1.5 km)
    assert abs(res["suggestions"][0]["distance_km"] - 3.3) < 0.05

    # Under heavy traffic (2.5x), an equidistant motorbike beats a car on scaled ETA.
    mix_riders = [
        _rider("car_r", vtype="car", lat=12.9716, lng=77.5900),
        _rider("bike_r", vtype="motorbike", lat=12.9716, lng=77.5900),
    ]
    same_mtx = {
        "source": "osrm-table",
        "includes_live_traffic": False,
        "cache_hit": False,
        "distances_km": [
            [0.0, 0.0, 5.0, 11.0],
            [0.0, 0.0, 5.0, 11.0],
            [5.0, 5.0, 0.0, 6.0],
            [11.0, 11.0, 6.0, 0.0],
        ],
        "durations_min": [
            [0.0, 0.0, 12.0, 26.0],
            [0.0, 0.0, 12.0, 26.0],
            [12.0, 12.0, 0.0, 14.0],
            [26.0, 26.0, 14.0, 0.0],
        ],
    }
    raw = solve_pickup_delivery_ortools(orders, mix_riders, traffic_factor=2.5, weather_factor=1.0, road_matrix=same_mtx)
    assert raw is not None
    assert raw["assignments"]["o1"]["rider_id"] == "bike_r"
