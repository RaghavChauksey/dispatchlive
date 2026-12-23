"""Solver tests exercising real OR-Tools pickup-and-delivery batching (runs on Python 3.12 CI / .venv312)."""
from __future__ import annotations

import sys
from pathlib import Path

DISPATCH_DIR = str(Path(__file__).resolve().parents[1])
if DISPATCH_DIR not in sys.path:
    sys.path.insert(0, DISPATCH_DIR)

from eligibility import check_eligibility
from engine import solve_dispatch
from ortools_solver import HAS_ORTOOLS, solve_pickup_delivery_ortools


def _rider(rid: str, vtype: str = "ev_scooter", cap_kg: float = 50.0, cold: bool = False, cod_cap: float = 10000.0, current_cod: float = 0.0, lat: float = 12.9716, lng: float = 77.5946):
    return {
        "id": rid,
        "name": rid,
        "vehicle_type": vtype,
        "lat": lat,
        "lng": lng,
        "on_shift": True,
        "capacity_kg": cap_kg,
        "capacity_vol": 2.0,
        "cold_chain": cold,
        "trust_score": 0.95,
        "cod_cap": cod_cap,
        "current_cod": current_cod,
        "shift_hours_limit": 8.0,
    }


def _order(oid: str, plat=12.9716, plng=77.5946, dlat=12.9800, dlng=77.6100, weight=1.0, cold=False, fragile=False, bulky=False, narrow=False, cod=0.0):
    return {
        "id": oid,
        "pickup_lat": plat,
        "pickup_lng": plng,
        "drop_lat": dlat,
        "drop_lng": dlng,
        "weight_kg": weight,
        "volume_m3": 0.05,
        "fragile": fragile,
        "temp_control": cold,
        "is_bulky": bulky,
        "narrow_lane": narrow,
        "urgency": "normal",
        "cod_amount": cod,
    }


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
    assert len(res["assignments"]) == 3
    assigned_riders = {a["rider_id"] for a in res["assignments"].values()}
    assert assigned_riders == {"r_near"}, f"Expected all 3 nearby orders batched on r_near, got {assigned_riders}"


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
    res = solve_dispatch(orders, riders)
    assert res["ortools_available"] is True
    assert res["solver"].startswith("ortools")
    by_order = {s["order_id"]: s for s in res["suggestions"]}
    assert by_order["o_bulky"]["rider_id"] == "tempo"
    assert by_order["o_narrow"]["rider_id"] == "ev"
    assert by_order["o_cod"]["rider_id"] == "tempo"
    # Confirm zero eligibility violations
    rider_map = {r["id"]: r for r in riders}
    order_map = {o["id"]: o for o in orders}
    for oid, s in by_order.items():
        assert check_eligibility(rider_map[s["rider_id"]], order_map[oid]) == []
