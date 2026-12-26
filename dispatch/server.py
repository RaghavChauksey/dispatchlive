import hmac
import os

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from engine import get_model_info, solve_dispatch

app = FastAPI(title="DispatchLive AI/ML Dispatch Engine", version="3.1.0")


def _verify_internal_token(x_dispatch_token: str | None) -> None:
    expected = os.getenv("DISPATCH_INTERNAL_TOKEN", "").strip()
    if not expected:
        return
    if not x_dispatch_token or not hmac.compare_digest(x_dispatch_token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Dispatch-Token")


class DispatchOrder(BaseModel):
    id: str
    pickup_lat: float
    pickup_lng: float
    drop_lat: float
    drop_lng: float
    weight_kg: float = 1.0
    volume_m3: float = 0.01
    fragile: bool = False
    temp_control: bool = False
    is_bulky: bool = False
    narrow_lane: bool = False
    urgency: str = "normal"
    cod_amount: float = 0.0


class DispatchRider(BaseModel):
    id: str
    name: str = ""
    vehicle_type: str = "ev_scooter"
    lat: float
    lng: float
    on_shift: bool = True
    capacity_kg: float = 50.0
    capacity_vol: float = 1.0
    cold_chain: bool = False
    base_fare_inr: float | None = None
    cost_per_km_inr: float | None = None
    cost_per_min_inr: float | None = None
    trust_score: float = 0.85
    cod_cap: float = 10000.0
    current_cod: float = 0.0
    shift_hours_limit: float = 8.0
    hours_used: float = 0.0
    current_load_kg: float = 0.0
    current_load_vol: float = 0.0
    active_orders: int = 0


class SuggestRequest(BaseModel):
    orders: list[DispatchOrder] = Field(default_factory=list)
    riders: list[DispatchRider] = Field(default_factory=list)
    traffic_factor: float = 1.0
    weather_factor: float = 1.0
    road_matrix: dict | None = None


@app.get("/healthz")
def healthz() -> dict:
    info = get_model_info()
    return {"status": "ok", "model_loaded": info["loaded"], "model_version": info["version"]}


@app.get("/model-info")
def model_info(x_dispatch_token: str | None = Header(default=None)) -> dict:
    _verify_internal_token(x_dispatch_token)
    return get_model_info()


@app.post("/suggest")
def suggest(payload: SuggestRequest, x_dispatch_token: str | None = Header(default=None)) -> dict:
    _verify_internal_token(x_dispatch_token)
    return solve_dispatch(
        orders=[o.model_dump() for o in payload.orders],
        riders=[r.model_dump() for r in payload.riders],
        traffic_factor=payload.traffic_factor,
        weather_factor=payload.weather_factor,
        road_matrix=payload.road_matrix,
    )
