"""Step 8 tests: LNS metaheuristic solver & OR-Tools vs LNS vs Greedy benchmark."""
from __future__ import annotations

import sys
from pathlib import Path

DISPATCH_DIR = str(Path(__file__).resolve().parents[1])
if DISPATCH_DIR not in sys.path:
    sys.path.insert(0, DISPATCH_DIR)

from metaheuristic_benchmark import (  # noqa: E402
    _evaluate_rider_route,
    make_benchmark_scenario,
    run_benchmark,
    solve_pickup_delivery_lns,
)
from ortools_solver import HAS_ORTOOLS  # noqa: E402


def test_lns_zero_violations_on_constrained_fleet() -> None:
    for seed in (11, 22, 33, 44, 55):
        orders, riders = make_benchmark_scenario(seed=seed, n_orders=10, n_riders=6)
        order_map = {o["id"]: o for o in orders}
        res = solve_pickup_delivery_lns(orders, riders, traffic_factor=1.2, weather_factor=1.1, iterations=40, seed=seed)
        assert res["solver"] == "lns-pdptw-v1"
        assert len(res["assignments"]) >= 8

        for r in riders:
            stops = res["routes"].get(r["id"], [])
            if stops:
                ok, _, _, _, _ = _evaluate_rider_route(r, stops, order_map, 1.2, 1.1)
                assert ok, f"Seed {seed}: LNS route violated eligibility.py for rider {r['id']}"


def test_lns_batches_nearby_orders() -> None:
    riders = [
        {
            "id": "r-ev",
            "name": "EV Scooter",
            "vehicle_type": "ev_scooter",
            "lat": 12.9716,
            "lng": 77.5946,
            "on_shift": True,
            "capacity_kg": 25.0,
            "capacity_vol": 0.5,
            "cold_chain": False,
            "trust_score": 0.95,
            "cod_cap": 10000.0,
            "current_cod": 0.0,
            "shift_hours_limit": 8.0,
            "hours_used": 0.0,
            "current_load_kg": 0.0,
            "current_load_vol": 0.0,
        },
        {
            "id": "r-ev-2",
            "name": "EV Scooter 2",
            "vehicle_type": "ev_scooter",
            "lat": 12.9718,
            "lng": 77.5948,
            "on_shift": True,
            "capacity_kg": 25.0,
            "capacity_vol": 0.5,
            "cold_chain": False,
            "trust_score": 0.95,
            "cod_cap": 10000.0,
            "current_cod": 0.0,
            "shift_hours_limit": 8.0,
            "hours_used": 0.0,
            "current_load_kg": 0.0,
            "current_load_vol": 0.0,
        },
    ]
    orders = [
        {
            "id": f"o-{i}",
            "pickup_lat": 12.9720 + i * 0.0002,
            "pickup_lng": 77.5950 + i * 0.0002,
            "drop_lat": 12.9850 + i * 0.0002,
            "drop_lng": 77.6100 + i * 0.0002,
            "weight_kg": 1.0,
            "volume_m3": 0.05,
            "fragile": False,
            "temp_control": False,
            "is_bulky": False,
            "narrow_lane": False,
            "urgency": "normal",
            "cod_amount": 0.0,
        }
        for i in range(3)
    ]
    res = solve_pickup_delivery_lns(orders, riders, iterations=60, seed=7)
    assert len(res["assignments"]) == 3
    assert len(res["routes"]) == 1  # All 3 nearby orders batched onto 1 rider


def test_benchmark_ortools_lns_greedy_zero_violations() -> None:
    report = run_benchmark(seeds=(101, 202))
    summary = report["summary"]
    assert summary["greedy"]["total_eligibility_violations"] == 0
    assert summary["lns"]["total_eligibility_violations"] == 0
    # LNS batches better than single-order greedy on total operating cost
    assert summary["lns"]["avg_operating_cost_inr"] <= summary["greedy"]["avg_operating_cost_inr"]
    if HAS_ORTOOLS:
        assert "ortools" in summary
        assert summary["ortools"]["total_eligibility_violations"] == 0
        assert summary["ortools"]["avg_operating_cost_inr"] <= summary["greedy"]["avg_operating_cost_inr"]
