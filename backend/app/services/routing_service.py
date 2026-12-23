"""Shared fastest-route computation service (TomTom live traffic -> OSRM -> Haversine fallback)."""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.config import get_settings
from app.geo import haversine_meters

_ROUTE_CACHE: dict[str, tuple[float, Any]] = {}
ROUTE_TTL_SEC = 300.0


def _cache_get(key: str) -> Any | None:
    hit = _ROUTE_CACHE.get(key)
    if hit and time.monotonic() < hit[0]:
        return hit[1]
    return None


def _cache_set(key: str, val: Any, ttl: float = ROUTE_TTL_SEC) -> None:
    _ROUTE_CACHE[key] = (time.monotonic() + ttl, val)


async def fetch_routes(
    pickup_lat: float,
    pickup_lng: float,
    drop_lat: float,
    drop_lng: float,
    rider_lat: float | None = None,
    rider_lng: float | None = None,
    alternatives: bool = True,
) -> dict[str, Any]:
    """Return candidate road routes ordered fastest-first.

    When rider_lat/rider_lng are provided, computes the multi-leg path:
    Rider -> Pickup -> Drop.
    """
    has_rider = rider_lat is not None and rider_lng is not None
    key = (
        f"rt:{'r' if has_rider else 'p'}:"
        f"{round(rider_lat, 4) if has_rider else ''},{round(rider_lng, 4) if has_rider else ''}->"
        f"{pickup_lat:.4f},{pickup_lng:.4f}->{drop_lat:.4f},{drop_lng:.4f}:alt={alternatives}"
    )
    cached = _cache_get(key)
    if cached is not None:
        return cached

    settings = get_settings()
    routes: list[dict[str, Any]] = []
    source = "haversine-fallback"
    live_traffic = False

    waypoints: list[tuple[float, float]] = []
    if has_rider:
        waypoints.append((float(rider_lat), float(rider_lng)))  # type: ignore[arg-type]
    waypoints.append((float(pickup_lat), float(pickup_lng)))
    waypoints.append((float(drop_lat), float(drop_lng)))

    # 1. TomTom Routing with live traffic if API key configured
    if settings.tomtom_api_key:
        try:
            coords = ":".join(f"{lat},{lng}" for lat, lng in waypoints)
            params: dict[str, Any] = {"key": settings.tomtom_api_key, "traffic": "true"}
            if alternatives and not has_rider:
                params["maxAlternatives"] = 2
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    f"https://api.tomtom.com/routing/1/calculateRoute/{coords}/json",
                    params=params,
                )
                if resp.status_code == 200:
                    data = resp.json().get("routes", [])
                    labels = ["Fastest", "Avoid Traffic", "Shortest"]
                    for idx, rt in enumerate(data):
                        summary = rt.get("summary", {})
                        polyline: list[list[float]] = []
                        for leg in rt.get("legs", []):
                            for p in leg.get("points", []):
                                polyline.append([float(p["latitude"]), float(p["longitude"])])
                        travel_sec = float(summary.get("travelTimeInSeconds", 0))
                        delay_sec = float(summary.get("trafficDelayInSeconds", 0))
                        routes.append(
                            {
                                "route_id": f"tomtom-{idx}",
                                "label": labels[idx] if idx < len(labels) else f"Option {idx + 1}",
                                "distance_km": round(float(summary.get("lengthInMeters", 0)) / 1000.0, 2),
                                "eta_min": max(1, int(round(travel_sec / 60.0))),
                                "traffic_delay_min": int(round(delay_sec / 60.0)),
                                "traffic_ratio": round(1.0 + (delay_sec / max(60.0, travel_sec - delay_sec)), 2),
                                "live_traffic": True,
                                "source": "tomtom-live",
                                "polyline": polyline,
                            }
                        )
                    if routes:
                        source = "tomtom-live"
                        live_traffic = True
        except Exception:
            routes = []

    # 2. Free OSRM public router
    if not routes:
        try:
            coords = ";".join(f"{lng},{lat}" for lat, lng in waypoints)
            url = f"{settings.osrm_base_url}/route/v1/driving/{coords}"
            params = {
                "overview": "full",
                "geometries": "geojson",
                "alternatives": "true" if (alternatives and not has_rider) else "false",
            }
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    raw = resp.json().get("routes", [])
                    for idx, rt in enumerate(raw[:3]):
                        geo_coords = rt.get("geometry", {}).get("coordinates", [])
                        polyline = [[float(lat), float(lng)] for lng, lat in geo_coords]
                        dist_km = round(float(rt.get("distance", 0.0)) / 1000.0, 2)
                        eta_min = max(1, int(round(float(rt.get("duration", 0.0)) / 60.0)))
                        label = "Fastest" if idx == 0 else ("Shortest" if dist_km < round(raw[0].get("distance", 0) / 1000.0, 2) else f"Alternative {idx + 1}")
                        routes.append(
                            {
                                "route_id": f"osrm-{idx}",
                                "label": label,
                                "distance_km": dist_km,
                                "eta_min": eta_min,
                                "traffic_delay_min": 0,
                                "traffic_ratio": 1.0,
                                "live_traffic": False,
                                "source": "osrm-estimated",
                                "polyline": polyline,
                            }
                        )
                    if routes:
                        source = "osrm-estimated"
        except Exception:
            routes = []

    # 3. Deterministic fallback when offline
    if not routes:
        total_m = 0.0
        for i in range(len(waypoints) - 1):
            total_m += haversine_meters(waypoints[i][0], waypoints[i][1], waypoints[i + 1][0], waypoints[i + 1][1])
        dist_km = round(total_m / 1000.0, 2)
        eta_min = max(3, int(round((dist_km / 24.0) * 60.0)))
        routes.append(
            {
                "route_id": "fallback-0",
                "label": "Fastest (Estimated)",
                "distance_km": dist_km,
                "eta_min": eta_min,
                "traffic_delay_min": 0,
                "traffic_ratio": 1.0,
                "live_traffic": False,
                "source": "haversine-fallback",
                "polyline": [[lat, lng] for lat, lng in waypoints],
            }
        )

    # Always sort fastest ETA first
    routes.sort(key=lambda r: (r["eta_min"], r["distance_km"]))

    out = {
        "source": source,
        "live_traffic": live_traffic,
        "traffic_label": "Live traffic active" if live_traffic else "Estimated, no live traffic",
        "routes": routes,
    }
    _cache_set(key, out)
    return out


async def compute_fastest_route(
    pickup_lat: float,
    pickup_lng: float,
    drop_lat: float,
    drop_lng: float,
    rider_lat: float | None = None,
    rider_lng: float | None = None,
) -> dict[str, Any]:
    """Compute and return the single fastest route (Rider -> Pickup -> Drop when rider GPS exists)."""
    data = await fetch_routes(
        pickup_lat=pickup_lat,
        pickup_lng=pickup_lng,
        drop_lat=drop_lat,
        drop_lng=drop_lng,
        rider_lat=rider_lat,
        rider_lng=rider_lng,
        alternatives=False,
    )
    fastest = dict(data["routes"][0])
    fastest["label"] = "Fastest"
    fastest["traffic_label"] = data["traffic_label"]
    fastest["includes_rider_approach"] = rider_lat is not None and rider_lng is not None
    return fastest
