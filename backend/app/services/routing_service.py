"""Shared fastest-route computation service (TomTom live traffic -> OSRM -> Haversine fallback)."""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.config import get_settings
from app.geo import haversine_meters

_ROUTE_CACHE: dict[str, tuple[float, Any]] = {}
_MATRIX_CACHE: dict[str, tuple[float, Any]] = {}
ROUTE_TTL_SEC = 300.0
MATRIX_TTL_SEC = 600.0


def _cache_get(key: str) -> Any | None:
    hit = _ROUTE_CACHE.get(key)
    if hit and time.monotonic() < hit[0]:
        return hit[1]
    return None


def _cache_set(key: str, val: Any, ttl: float = ROUTE_TTL_SEC) -> None:
    _ROUTE_CACHE[key] = (time.monotonic() + ttl, val)


def clear_matrix_cache() -> None:
    _MATRIX_CACHE.clear()


def _matrix_cache_key(points: list[tuple[float, float]], precision: int = 3) -> str:
    """Build deterministic cache key from rounded coordinates (~110 m grid at precision=3)."""
    rounded = ";".join(f"{round(float(lat), precision):.{precision}f},{round(float(lng), precision):.{precision}f}" for lat, lng in points)
    return f"mtx:p{precision}:{rounded}"


def _build_haversine_matrix(points: list[tuple[float, float]], speed_kmh: float = 28.0) -> dict[str, Any]:
    n = len(points)
    distances_km: list[list[float]] = []
    durations_min: list[list[float]] = []
    for i in range(n):
        d_row: list[float] = []
        t_row: list[float] = []
        for j in range(n):
            if i == j:
                d_row.append(0.0)
                t_row.append(0.0)
            else:
                km = haversine_meters(points[i][0], points[i][1], points[j][0], points[j][1]) / 1000.0
                d_row.append(round(km, 3))
                t_row.append(round((km / speed_kmh) * 60.0, 2))
        distances_km.append(d_row)
        durations_min.append(t_row)
    return {
        "source": "haversine-fallback",
        "includes_live_traffic": False,
        "avg_traffic_ratio": 1.0,
        "distances_km": distances_km,
        "durations_min": durations_min,
        "cache_hit": False,
    }


async def compute_road_matrix(
    points: list[tuple[float, float]],
    precision: int = 3,
    ttl_sec: float = MATRIX_TTL_SEC,
) -> dict[str, Any]:
    """Compute an N×N road distance (km) & duration (min) matrix.

    Provider priority:
    1. TomTom Matrix Routing v2 (live traffic) when TOMTOM_API_KEY is configured and N <= 10.
    2. Free OSRM Table API (`/table/v1/driving/...`) for real road distances/times.
    3. Deterministic Haversine fallback when offline.

    Cached in memory by rounded coordinates to stay inside free quotas.
    """
    n = len(points)
    if n == 0:
        return {
            "source": "empty",
            "includes_live_traffic": False,
            "avg_traffic_ratio": 1.0,
            "distances_km": [],
            "durations_min": [],
            "cache_hit": False,
        }

    key = _matrix_cache_key(points, precision=precision)
    hit = _MATRIX_CACHE.get(key)
    if hit and time.monotonic() < hit[0]:
        return {**hit[1], "cache_hit": True}

    settings = get_settings()
    result: dict[str, Any] | None = None

    # 1. TomTom Matrix Routing v2 (live traffic)
    if settings.tomtom_api_key and n <= 10:
        try:
            body = {
                "origins": [{"point": {"latitude": float(lat), "longitude": float(lng)}} for lat, lng in points],
                "destinations": [{"point": {"latitude": float(lat), "longitude": float(lng)}} for lat, lng in points],
                "options": {"traffic": "live", "departAt": "now", "travelMode": "car"},
            }
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.post(
                    "https://api.tomtom.com/routing/matrix/2",
                    params={"key": settings.tomtom_api_key},
                    json=body,
                )
                if resp.status_code == 200:
                    data = resp.json().get("data", [])
                    distances_km = [[0.0] * n for _ in range(n)]
                    durations_min = [[0.0] * n for _ in range(n)]
                    ratios: list[float] = []
                    for cell in data:
                        i = int(cell["originIndex"])
                        j = int(cell["destinationIndex"])
                        summary = cell.get("routeSummary") or {}
                        dist_m = float(summary.get("lengthInMeters", 0.0))
                        travel_s = float(summary.get("travelTimeInSeconds", 0.0))
                        delay_s = float(summary.get("trafficDelayInSeconds", 0.0))
                        distances_km[i][j] = round(dist_m / 1000.0, 3)
                        durations_min[i][j] = round(travel_s / 60.0, 2)
                        if i != j and travel_s > 0:
                            base_s = max(30.0, travel_s - delay_s)
                            ratios.append(1.0 + delay_s / base_s)
                    if data:
                        avg_ratio = round(sum(ratios) / len(ratios), 2) if ratios else 1.0
                        result = {
                            "source": "tomtom-matrix-live",
                            "includes_live_traffic": True,
                            "avg_traffic_ratio": max(1.0, avg_ratio),
                            "distances_km": distances_km,
                            "durations_min": durations_min,
                            "cache_hit": False,
                        }
        except Exception:
            result = None

    # 2. Free OSRM Table API (real road distances & free-flow durations)
    if result is None and n <= 50:
        try:
            coords = ";".join(f"{float(lng):.5f},{float(lat):.5f}" for lat, lng in points)
            url = f"{settings.osrm_base_url}/table/v1/driving/{coords}"
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, params={"annotations": "duration,distance"})
                if resp.status_code == 200:
                    payload = resp.json()
                    raw_d = payload.get("distances")
                    raw_t = payload.get("durations")
                    if payload.get("code") == "Ok" and raw_d and raw_t and len(raw_d) == n and len(raw_t) == n:
                        distances_km = []
                        durations_min = []
                        for i in range(n):
                            d_row: list[float] = []
                            t_row: list[float] = []
                            for j in range(n):
                                dij = raw_d[i][j]
                                tij = raw_t[i][j]
                                if dij is None or tij is None:
                                    km = haversine_meters(points[i][0], points[i][1], points[j][0], points[j][1]) / 1000.0
                                    d_row.append(round(km, 3))
                                    t_row.append(round((km / 28.0) * 60.0, 2))
                                else:
                                    d_row.append(round(float(dij) / 1000.0, 3))
                                    t_row.append(round(float(tij) / 60.0, 2))
                            distances_km.append(d_row)
                            durations_min.append(t_row)
                        result = {
                            "source": "osrm-table",
                            "includes_live_traffic": False,
                            "avg_traffic_ratio": 1.0,
                            "distances_km": distances_km,
                            "durations_min": durations_min,
                            "cache_hit": False,
                        }
        except Exception:
            result = None

    # 3. Offline Haversine fallback
    if result is None:
        result = _build_haversine_matrix(points)

    _MATRIX_CACHE[key] = (time.monotonic() + ttl_sec, result)
    return result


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
