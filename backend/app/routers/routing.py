"""Real road routing, alternative routes, geocoding, live weather & congestion hotspots.

Provider strategy (zero cost out of the box):
- If TOMTOM_API_KEY is configured: TomTom Routing (live traffic + alternatives) & TomTom flow tiles.
- Otherwise (free fallback): OSRM public router with alternatives=true (clearly labelled
  "estimated, no live traffic"), Nominatim geocoding, Open-Meteo weather (free, no key),
  and GPS-derived congestion hotspots computed from our own rider location_pings!
All responses are cached in-memory by rounded coordinates for several minutes to protect quotas.
"""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthUser, get_current_user
from app.config import get_settings
from app.db import get_db
from app.geo import haversine_meters
from app.models import LocationPing

router = APIRouter(prefix="/api/v1/routing", tags=["routing"])

_CACHE: dict[str, tuple[float, Any]] = {}
ROUTE_TTL_SEC = 300.0
GEO_TTL_SEC = 600.0
WEATHER_TTL_SEC = 600.0


def _cache_get(key: str) -> Any | None:
    hit = _CACHE.get(key)
    if hit and time.monotonic() < hit[0]:
        return hit[1]
    return None


def _cache_set(key: str, val: Any, ttl: float) -> None:
    _CACHE[key] = (time.monotonic() + ttl, val)


class RouteRequest(BaseModel):
    pickup_lat: float = Field(ge=-90, le=90)
    pickup_lng: float = Field(ge=-180, le=180)
    drop_lat: float = Field(ge=-90, le=90)
    drop_lng: float = Field(ge=-180, le=180)


@router.get("/geocode")
async def geocode_address(
    q: str = Query(..., min_length=2, max_length=200),
    limit: int = Query(default=5, ge=1, le=10),
    _user: AuthUser = Depends(get_current_user),
):
    key = f"geo:{q.lower().strip()}:{limit}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    settings = get_settings()
    results: list[dict[str, Any]] = []
    if settings.tomtom_api_key:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    f"https://api.tomtom.com/search/2/geocode/{q}.json",
                    params={"key": settings.tomtom_api_key, "limit": limit},
                )
                if resp.status_code == 200:
                    for item in resp.json().get("results", []):
                        pos = item.get("position", {})
                        results.append(
                            {
                                "label": item.get("address", {}).get("freeformAddress", q),
                                "lat": float(pos.get("lat", 0.0)),
                                "lng": float(pos.get("lon", 0.0)),
                                "source": "tomtom",
                            }
                        )
        except Exception:
            results = []

    if not results:
        try:
            async with httpx.AsyncClient(timeout=5.0, headers={"User-Agent": "DispatchLive/1.0"}) as client:
                resp = await client.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"q": q, "format": "json", "limit": limit},
                )
                if resp.status_code == 200:
                    for item in resp.json():
                        results.append(
                            {
                                "label": item.get("display_name", q),
                                "lat": float(item["lat"]),
                                "lng": float(item["lon"]),
                                "source": "nominatim",
                            }
                        )
        except Exception:
            results = []

    _cache_set(key, results, GEO_TTL_SEC)
    return results


@router.post("/routes")
async def get_alternative_routes(
    payload: RouteRequest,
    _user: AuthUser = Depends(get_current_user),
):
    key = f"rt:{payload.pickup_lat:.4f},{payload.pickup_lng:.4f}->{payload.drop_lat:.4f},{payload.drop_lng:.4f}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    settings = get_settings()
    routes: list[dict[str, Any]] = []
    source = "haversine-fallback"
    live_traffic = False

    # 1. TomTom Routing with live traffic if key configured
    if settings.tomtom_api_key:
        try:
            coords = f"{payload.pickup_lat},{payload.pickup_lng}:{payload.drop_lat},{payload.drop_lng}"
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    f"https://api.tomtom.com/routing/1/calculateRoute/{coords}/json",
                    params={"key": settings.tomtom_api_key, "traffic": "true", "maxAlternatives": 2},
                )
                if resp.status_code == 200:
                    data = resp.json().get("routes", [])
                    labels = ["Fastest", "Avoid Traffic", "Shortest"]
                    for idx, rt in enumerate(data):
                        summary = rt.get("summary", {})
                        pts = rt.get("legs", [{}])[0].get("points", [])
                        polyline = [[float(p["latitude"]), float(p["longitude"])] for p in pts]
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

    # 2. Free OSRM public router with alternatives=true (no live traffic)
    if not routes:
        try:
            url = (
                f"{settings.osrm_base_url}/route/v1/driving/"
                f"{payload.pickup_lng},{payload.pickup_lat};{payload.drop_lng},{payload.drop_lat}"
            )
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(url, params={"alternatives": "true", "overview": "full", "geometries": "geojson"})
                if resp.status_code == 200:
                    raw = resp.json().get("routes", [])
                    for idx, rt in enumerate(raw[:3]):
                        coords = rt.get("geometry", {}).get("coordinates", [])
                        polyline = [[float(lat), float(lng)] for lng, lat in coords]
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
        dist_km = round(haversine_meters(payload.pickup_lat, payload.pickup_lng, payload.drop_lat, payload.drop_lng) / 1000.0, 2)
        eta_min = max(3, int(round((dist_km / 24.0) * 60.0)))
        routes.append(
            {
                "route_id": "fallback-0",
                "label": "Estimated (Straight Line)",
                "distance_km": dist_km,
                "eta_min": eta_min,
                "traffic_delay_min": 0,
                "traffic_ratio": 1.0,
                "live_traffic": False,
                "source": "haversine-fallback",
                "polyline": [[payload.pickup_lat, payload.pickup_lng], [payload.drop_lat, payload.drop_lng]],
            }
        )

    out = {
        "source": source,
        "live_traffic": live_traffic,
        "traffic_label": "Live traffic active" if live_traffic else "Estimated, no live traffic",
        "routes": routes,
    }
    _cache_set(key, out, ROUTE_TTL_SEC)
    return out


@router.get("/weather")
async def get_live_weather(
    lat: float = Query(default=12.9716, ge=-90, le=90),
    lng: float = Query(default=77.5946, ge=-180, le=180),
    _user: AuthUser = Depends(get_current_user),
):
    """Fetch live weather from Open-Meteo (free, no API key) and compute weather_factor."""
    key = f"wx:{lat:.2f},{lng:.2f}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    result = {
        "temperature_c": None,
        "precipitation_mm": 0.0,
        "wind_kmh": 0.0,
        "is_raining": False,
        "weather_factor": 1.0,
        "condition": "Unknown (fallback)",
        "source": "fallback",
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={"latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation,wind_speed_10m"},
            )
            if resp.status_code == 200:
                cur = resp.json().get("current", {})
                precip = float(cur.get("precipitation", 0.0) or 0.0)
                temp = cur.get("temperature_2m")
                wind = float(cur.get("wind_speed_10m", 0.0) or 0.0)
                if precip >= 4.0:
                    w_factor, cond = 1.45, "Heavy Rain"
                elif precip >= 0.2:
                    w_factor, cond = 1.25, "Light Rain"
                elif wind >= 35.0:
                    w_factor, cond = 1.15, "High Wind"
                else:
                    w_factor, cond = 1.0, "Clear"
                result = {
                    "temperature_c": temp,
                    "precipitation_mm": round(precip, 2),
                    "wind_kmh": round(wind, 1),
                    "is_raining": precip >= 0.2,
                    "weather_factor": w_factor,
                    "condition": cond,
                    "source": "open-meteo",
                }
    except Exception:
        pass

    _cache_set(key, result, WEATHER_TTL_SEC)
    return result


@router.get("/traffic-hotspots")
async def get_traffic_hotspots(
    minutes: int = Query(default=15, ge=5, le=120),
    user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Derive Top 5 congested zones from live rider GPS speed ÷ free-flow (28 km/h = 7.78 m/s).
    Also returns optional TomTom raster tile URL when TOMTOM_API_KEY is configured.
    """
    settings = get_settings()
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    stmt = select(LocationPing).where(LocationPing.recorded_at >= cutoff)
    if user.role != "super_admin":
        stmt = stmt.where(LocationPing.org_id == user.org_id)
    pings = (await db.execute(stmt)).scalars().all()

    free_flow_mps = 7.78  # ~28 km/h urban baseline
    cells: dict[tuple[float, float], list[float]] = defaultdict(list)
    for p in pings:
        if p.speed_mps is None or p.speed_mps < 0:
            continue
        cell = (round(p.lat, 2), round(p.lng, 2))
        cells[cell].append(float(p.speed_mps))

    zones: list[dict[str, Any]] = []
    for (clat, clng), speeds in cells.items():
        avg_mps = sum(speeds) / len(speeds)
        avg_kmh = round(avg_mps * 3.6, 1)
        congestion_ratio = round(min(3.0, max(1.0, free_flow_mps / max(1.0, avg_mps))), 2)
        level = "severe" if congestion_ratio >= 2.0 else ("moderate" if congestion_ratio >= 1.35 else "clear")
        zones.append(
            {
                "zone_id": f"{clat},{clng}",
                "label": f"Grid ({clat:.2f}, {clng:.2f})",
                "lat": clat,
                "lng": clng,
                "avg_speed_kmh": avg_kmh,
                "traffic_ratio": congestion_ratio,
                "sample_count": len(speeds),
                "level": level,
            }
        )

    zones.sort(key=lambda z: (-z["traffic_ratio"], -z["sample_count"]))
    top5 = zones[:5]

    tomtom_tile = (
        f"https://api.tomtom.com/traffic/map/4/tile/flow/relative0/{{z}}/{{x}}/{{y}}.png?key={settings.tomtom_api_key}"
        if settings.tomtom_api_key
        else None
    )
    return {
        "source": "rider-gps-derived",
        "window_minutes": minutes,
        "hotspots": top5,
        "traffic_tile_url": tomtom_tile,
        "max_traffic_ratio": top5[0]["traffic_ratio"] if top5 else 1.0,
    }
