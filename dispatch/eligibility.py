"""Single source of truth for vehicle costs and rider/order eligibility rules.

Used identically by:
- Manual assignment (backend/app/routers/orders.py)
- AI/ML suggestion & auto-allotment (dispatch/engine.py)
- OR-Tools pickup-and-delivery batching (dispatch/ortools_solver.py)

Kept rules (per project scope):
1. On-shift required
2. Cold-chain required for temp_control orders
3. Minimum trust (>= 0.75) for fragile orders
4. Weight capacity & volume capacity
5. Bulky items require bulky vehicle classes (tempo, tata_ace, mini_truck, van, refrigerated_van)
6. Narrow-lane / congested market orders restrict large 4-wheelers
7. Cash-on-Delivery (COD) cap enforcement
8. Remaining shift hours
9. Per-vehicle operating cost table (cost minimization)
"""
from __future__ import annotations

from typing import Any

# Base fare (INR), cost per km (INR), cost per minute (INR)
VEHICLE_COST_TABLE: dict[str, dict[str, float]] = {
    "bicycle": {"base_fare_inr": 15.0, "cost_per_km_inr": 2.5, "cost_per_min_inr": 0.6},
    "ev_scooter": {"base_fare_inr": 20.0, "cost_per_km_inr": 4.0, "cost_per_min_inr": 0.9},
    "cargo_bike": {"base_fare_inr": 22.0, "cost_per_km_inr": 5.5, "cost_per_min_inr": 1.0},
    "bike": {"base_fare_inr": 25.0, "cost_per_km_inr": 7.0, "cost_per_min_inr": 1.1},
    "motorbike": {"base_fare_inr": 25.0, "cost_per_km_inr": 7.5, "cost_per_min_inr": 1.1},
    "car": {"base_fare_inr": 45.0, "cost_per_km_inr": 12.0, "cost_per_min_inr": 1.6},
    "tempo": {"base_fare_inr": 65.0, "cost_per_km_inr": 14.0, "cost_per_min_inr": 1.8},
    "tata_ace": {"base_fare_inr": 90.0, "cost_per_km_inr": 18.0, "cost_per_min_inr": 2.2},
    "mini_truck": {"base_fare_inr": 95.0, "cost_per_km_inr": 19.0, "cost_per_min_inr": 2.3},
    "van": {"base_fare_inr": 75.0, "cost_per_km_inr": 16.0, "cost_per_min_inr": 2.0},
    "refrigerated_van": {"base_fare_inr": 95.0, "cost_per_km_inr": 20.0, "cost_per_min_inr": 2.4},
}

BULKY_VEHICLE_TYPES = {"tempo", "tata_ace", "mini_truck", "van", "refrigerated_van"}
NARROW_LANE_ALLOWED_TYPES = {"bicycle", "ev_scooter", "cargo_bike", "bike", "motorbike"}

# Per-vehicle road-time scaling:
# - traffic_sensitivity: how much extra congestion delay affects this vehicle (bikes < cars < vans/trucks)
# - rain_sensitivity: how much precipitation slows this vehicle (open 2-wheelers > enclosed vans/cars)
# - free_flow_time_factor: baseline multiplier relative to a typical urban car duration (1.0)
VEHICLE_TIME_SCALING: dict[str, dict[str, float]] = {
    "bicycle":          {"free_flow_time_factor": 1.35, "traffic_sensitivity": 0.20, "rain_sensitivity": 0.85},
    "ev_scooter":       {"free_flow_time_factor": 1.00, "traffic_sensitivity": 0.45, "rain_sensitivity": 0.75},
    "cargo_bike":       {"free_flow_time_factor": 1.05, "traffic_sensitivity": 0.50, "rain_sensitivity": 0.80},
    "bike":             {"free_flow_time_factor": 0.96, "traffic_sensitivity": 0.45, "rain_sensitivity": 0.75},
    "motorbike":        {"free_flow_time_factor": 0.94, "traffic_sensitivity": 0.45, "rain_sensitivity": 0.75},
    "car":              {"free_flow_time_factor": 1.00, "traffic_sensitivity": 1.00, "rain_sensitivity": 0.50},
    "tempo":            {"free_flow_time_factor": 1.12, "traffic_sensitivity": 1.15, "rain_sensitivity": 0.42},
    "tata_ace":         {"free_flow_time_factor": 1.20, "traffic_sensitivity": 1.25, "rain_sensitivity": 0.38},
    "mini_truck":       {"free_flow_time_factor": 1.22, "traffic_sensitivity": 1.30, "rain_sensitivity": 0.38},
    "van":              {"free_flow_time_factor": 1.12, "traffic_sensitivity": 1.20, "rain_sensitivity": 0.36},
    "refrigerated_van": {"free_flow_time_factor": 1.16, "traffic_sensitivity": 1.25, "rain_sensitivity": 0.35},
}


def get_vehicle_time_scaling(vehicle_type: str) -> dict[str, float]:
    vt = str(vehicle_type or "ev_scooter").lower()
    return dict(VEHICLE_TIME_SCALING.get(vt, VEHICLE_TIME_SCALING["ev_scooter"]))


def scale_travel_time_for_vehicle(
    base_duration_min: float,
    vehicle_type: str,
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
    includes_live_traffic: bool = False,
) -> float:
    """Scale a road-matrix duration (minutes) for vehicle class, traffic, and rain.

    Bikes/scooters lose significantly less time in traffic than cars, tempos, and vans.
    If ``includes_live_traffic`` is True (e.g. TomTom live matrix), traffic is adjusted
    *relative* to a car baseline (1.0) instead of multiplying the delay twice.
    """
    sc = get_vehicle_time_scaling(vehicle_type)
    tf = max(1.0, float(traffic_factor))
    wf = max(1.0, float(weather_factor))

    if includes_live_traffic:
        # Base duration already contains car-level live traffic `tf`.
        # Re-scale to this vehicle's traffic sensitivity without double-counting.
        car_delay = max(0.0, tf - 1.0)
        eff_traffic = (1.0 + car_delay * sc["traffic_sensitivity"]) / tf
    else:
        eff_traffic = 1.0 + (tf - 1.0) * sc["traffic_sensitivity"]

    eff_rain = 1.0 + (wf - 1.0) * sc["rain_sensitivity"]
    return max(0.0, float(base_duration_min) * sc["free_flow_time_factor"] * eff_traffic * eff_rain)


def get_vehicle_cost_profile(vehicle_type: str, override: dict[str, Any] | None = None) -> dict[str, float]:
    vt = str(vehicle_type or "ev_scooter").lower()
    base = dict(VEHICLE_COST_TABLE.get(vt, VEHICLE_COST_TABLE["ev_scooter"]))
    if override:
        for k in ("base_fare_inr", "cost_per_km_inr", "cost_per_min_inr"):
            if override.get(k) is not None:
                base[k] = float(override[k])
    return base


def compute_trip_cost_breakdown(
    vehicle_type: str,
    total_km: float,
    eta_min: float,
    batched_orders: int = 1,
    urgency: str = "normal",
    cost_override: dict[str, Any] | None = None,
) -> dict[str, float]:
    prof = get_vehicle_cost_profile(vehicle_type, cost_override)
    base_fare = prof["base_fare_inr"]
    dist_cost = round(total_km * prof["cost_per_km_inr"], 2)
    time_cost = round(eta_min * prof["cost_per_min_inr"], 2)
    lateness_penalty = round(15.0 if str(urgency).lower() in ("urgent", "critical") and eta_min > 30 else 0.0, 2)
    batching_saving = round((batched_orders - 1) * 18.0 if batched_orders > 1 else 0.0, 2)
    total = round(max(base_fare, base_fare + dist_cost + time_cost + lateness_penalty - batching_saving), 2)
    return {
        "vehicle_type": str(vehicle_type or "ev_scooter").lower(),  # type: ignore[dict-item]
        "base_fare_inr": base_fare,
        "distance_cost_inr": dist_cost,
        "time_cost_inr": time_cost,
        "lateness_penalty_inr": lateness_penalty,
        "batching_saving_inr": batching_saving,
        "total_inr": total,
    }


def check_eligibility(
    rider: dict[str, Any],
    order: dict[str, Any],
    load_kg: float = 0.0,
    load_vol: float = 0.0,
    hours_used: float = 0.0,
    trip_hours: float = 0.0,
) -> list[str]:
    """Return list of violated hard-constraint reasons (empty list = eligible)."""
    reasons: list[str] = []
    vtype = str(rider.get("vehicle_type") or "ev_scooter").lower()

    if not rider.get("on_shift", False):
        reasons.append("Rider is off shift")
    if order.get("temp_control") and not rider.get("cold_chain", False):
        reasons.append("No cold storage")
    if order.get("fragile") and float(rider.get("trust_score", 0.0)) < 0.75:
        reasons.append("Trust score below 0.75 for fragile order")
    if order.get("is_bulky") and vtype not in BULKY_VEHICLE_TYPES:
        reasons.append("Bulky item requires tempo, Tata Ace, mini-truck, or van")
    if order.get("narrow_lane") and vtype not in NARROW_LANE_ALLOWED_TYPES:
        reasons.append("Narrow lane restricts large 4-wheeler/truck access")
    if load_kg + float(order.get("weight_kg", 0.0)) > float(rider.get("capacity_kg", 50.0)):
        reasons.append("Too heavy for vehicle capacity")
    if load_vol + float(order.get("volume_m3", 0.0)) > float(rider.get("capacity_vol", 1.0)):
        reasons.append("Exceeds vehicle volume capacity")
    cod_amount = float(order.get("cod_amount", 0.0))
    if cod_amount > 0 and (float(rider.get("current_cod", 0.0)) + cod_amount) > float(rider.get("cod_cap", 0.0)):
        reasons.append("COD cap reached — deposit cash first")
    if hours_used + trip_hours > float(rider.get("shift_hours_limit", 8.0)):
        reasons.append("Shift ending soon")
    return reasons
