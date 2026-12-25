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
from app.services.routing_service import fetch_routes

router = APIRouter(prefix="/api/v1/routing", tags=["routing"])

_CACHE: dict[str, tuple[float, Any]] = {}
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
    return await fetch_routes(
        pickup_lat=payload.pickup_lat,
        pickup_lng=payload.pickup_lng,
        drop_lat=payload.drop_lat,
        drop_lng=payload.drop_lng,
        alternatives=True,
    )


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

    tile_key = settings.tomtom_tile_api_key or settings.tomtom_api_key
    tomtom_tile = (
        f"https://api.tomtom.com/traffic/map/4/tile/flow/relative0/{{z}}/{{x}}/{{y}}.png?key={tile_key}"
        if tile_key
        else None
    )
    return {
        "source": "rider-gps-derived",
        "window_minutes": minutes,
        "hotspots": top5,
        "traffic_tile_url": tomtom_tile,
        "max_traffic_ratio": top5[0]["traffic_ratio"] if top5 else 1.0,
    }


@router.get("/incidents")
async def get_traffic_incidents(
    min_lat: float = Query(default=12.88, ge=-90, le=90),
    min_lng: float = Query(default=77.49, ge=-180, le=180),
    max_lat: float = Query(default=13.10, ge=-90, le=90),
    max_lng: float = Query(default=77.73, ge=-180, le=180),
    _user: AuthUser = Depends(get_current_user),
):
    """Fetch live TomTom Traffic Incidents v5 (road closures, jams, accidents) for bbox.
    Returns empty list with source='unconfigured' when TOMTOM_API_KEY is unset.
    """
    settings = get_settings()
    if not settings.tomtom_api_key:
        return {"source": "unconfigured", "incidents": [], "count": 0}

    key = f"inc:{min_lat:.2f},{min_lng:.2f},{max_lat:.2f},{max_lng:.2f}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    incidents: list[dict[str, Any]] = []
    source = "tomtom-incidents-error"
    bbox = f"{min_lng},{min_lat},{max_lng},{max_lat}"
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                "https://api.tomtom.com/traffic/services/5/incidentDetails",
                params={
                    "key": settings.tomtom_api_key,
                    "bbox": bbox,
                    "fields": "{incidents{type,geometry{type,coordinates},properties{id,iconCategory,magnitudeOfDelay,events{description},from,to,delay}}}",
                    "language": "en-GB",
                    "timeValidityFilter": "present",
                },
            )
            if resp.status_code == 200:
                source = "tomtom-incidents-live"
                raw = resp.json().get("incidents", [])
                for inc in raw[:30]:
                    geom = inc.get("geometry") or {}
                    coords = geom.get("coordinates") or []
                    # Point: [lng, lat]; LineString: [[lng, lat], ...]
                    lat = lng = None
                    if geom.get("type") == "Point" and len(coords) >= 2:
                        lng, lat = float(coords[0]), float(coords[1])
                    elif geom.get("type") == "LineString" and coords:
                        mid = coords[len(coords) // 2]
                        lng, lat = float(mid[0]), float(mid[1])
                    if lat is None or lng is None:
                        continue
                    props = inc.get("properties") or {}
                    events = props.get("events") or []
                    desc = events[0].get("description", "Traffic incident") if events else "Traffic incident"
                    mag = int(props.get("magnitudeOfDelay") or 0)
                    delay_s = float(props.get("delay") or 0.0)
                    incidents.append(
                        {
                            "id": str(props.get("id") or f"{lat:.4f},{lng:.4f}"),
                            "lat": lat,
                            "lng": lng,
                            "description": desc,
                            "from_road": props.get("from"),
                            "to_road": props.get("to"),
                            "severity": "major" if mag >= 3 else ("moderate" if mag == 2 else "minor"),
                            "delay_min": int(round(delay_s / 60.0)),
                            "icon_category": int(props.get("iconCategory") or 0),
                        }
                    )
    except Exception:
        incidents = []

    out = {"source": source, "incidents": incidents, "count": len(incidents)}
    _cache_set(key, out, 180.0)
    return out
