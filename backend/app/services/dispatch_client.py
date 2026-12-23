"""Client for internal AI/ML dispatch optimization microservice with local solver fallback."""
import sys
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings


def _ensure_dispatch_path() -> None:
    dispatch_dir = str(Path(__file__).resolve().parents[3] / "dispatch")
    if dispatch_dir not in sys.path:
        sys.path.insert(0, dispatch_dir)


def _local_fallback(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float,
    weather_factor: float,
    road_matrix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _ensure_dispatch_path()
    from engine import solve_dispatch  # type: ignore

    return solve_dispatch(
        orders=orders,
        riders=riders,
        traffic_factor=traffic_factor,
        weather_factor=weather_factor,
        road_matrix=road_matrix,
    )


async def fetch_model_info() -> dict[str, Any]:
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.dispatch_engine_url}/model-info")
            if resp.status_code == 200:
                return resp.json()
    except Exception:
        pass
    _ensure_dispatch_path()
    from engine import get_model_info  # type: ignore

    return get_model_info()


async def request_dispatch_suggestions(
    orders: list[dict[str, Any]],
    riders: list[dict[str, Any]],
    traffic_factor: float = 1.0,
    weather_factor: float = 1.0,
    road_matrix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    payload: dict[str, Any] = {
        "orders": orders,
        "riders": riders,
        "traffic_factor": traffic_factor,
        "weather_factor": weather_factor,
        "road_matrix": road_matrix,
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{settings.dispatch_engine_url}/suggest", json=payload)
            if resp.status_code == 200:
                return resp.json()
    except Exception:
        pass
    return _local_fallback(orders, riders, traffic_factor, weather_factor, road_matrix=road_matrix)
