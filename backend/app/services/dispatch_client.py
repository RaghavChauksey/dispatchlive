"""Client for internal AI/ML dispatch optimization microservice with fast local OR-Tools fallback."""
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings

# Circuit breaker: avoid paying a 3-5s Windows TCP connect-refused delay on every call
# when running single-process without a separate microservice on port 8001.
_REMOTE_DOWN_UNTIL: float = 0.0
_REMOTE_RETRY_SEC: float = 30.0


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
    global _REMOTE_DOWN_UNTIL
    settings = get_settings()
    headers = {"X-Dispatch-Token": settings.dispatch_internal_token} if settings.dispatch_internal_token else {}
    if time.monotonic() >= _REMOTE_DOWN_UNTIL:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=0.35)) as client:
                resp = await client.get(f"{settings.dispatch_engine_url}/model-info", headers=headers)
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            _REMOTE_DOWN_UNTIL = time.monotonic() + _REMOTE_RETRY_SEC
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
    global _REMOTE_DOWN_UNTIL
    settings = get_settings()
    payload: dict[str, Any] = {
        "orders": orders,
        "riders": riders,
        "traffic_factor": traffic_factor,
        "weather_factor": weather_factor,
        "road_matrix": road_matrix,
    }
    headers = {"X-Dispatch-Token": settings.dispatch_internal_token} if settings.dispatch_internal_token else {}
    if time.monotonic() >= _REMOTE_DOWN_UNTIL:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=0.35)) as client:
                resp = await client.post(f"{settings.dispatch_engine_url}/suggest", json=payload, headers=headers)
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            _REMOTE_DOWN_UNTIL = time.monotonic() + _REMOTE_RETRY_SEC
    return _local_fallback(orders, riders, traffic_factor, weather_factor, road_matrix=road_matrix)
