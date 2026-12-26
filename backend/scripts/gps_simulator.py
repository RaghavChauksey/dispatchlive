"""GPS Simulator: drives demo riders along OSRM road routes (or interpolated paths offline)."""
import argparse
import asyncio
import time
from datetime import datetime, timezone

import httpx


def interpolate_route(start: tuple[float, float], end: tuple[float, float], steps: int = 20) -> list[tuple[float, float]]:
    return [
        (
            start[0] + (end[0] - start[0]) * (i / steps),
            start[1] + (end[1] - start[1]) * (i / steps),
        )
        for i in range(steps + 1)
    ]


async def fetch_osrm_route(start: tuple[float, float], end: tuple[float, float]) -> list[tuple[float, float]]:
    url = f"https://router.project-osrm.org/route/v1/driving/{start[1]},{start[0]};{end[1]},{end[0]}?overview=full&geometries=geojson"
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                coords = resp.json()["routes"][0]["geometry"]["coordinates"]
                return [(lat, lng) for lng, lat in coords]
    except Exception:
        pass
    return interpolate_route(start, end, steps=24)


async def simulate_rider(base_url: str, email: str, password: str, start: tuple[float, float], end: tuple[float, float], interval_sec: float, max_steps: int) -> None:
    async with httpx.AsyncClient(timeout=10.0) as client:
        login = await client.post(
            f"{base_url}/api/v1/auth/login",
            json={"email": email, "password": password, "device_uid": f"sim-{email}", "platform": "simulator"},
        )
        login.raise_for_status()
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        await client.post(f"{base_url}/api/v1/riders/shift", headers=headers, json={"on_shift": True})
        route = await fetch_osrm_route(start, end)
        seq = int(time.time())

        for i, (lat, lng) in enumerate(route[:max_steps]):
            seq += 1
            payload = {
                "device_id": f"sim-{email}",
                "pings": [
                    {
                        "seq": seq,
                        "lat": round(lat, 6),
                        "lng": round(lng, 6),
                        "accuracy_m": 6.5,
                        "speed_mps": 7.8,
                        "heading": 90.0,
                        "battery_pct": max(15.0, 96.0 - i * 0.5),
                        "recorded_at": datetime.now(timezone.utc).isoformat(),
                    }
                ],
            }
            resp = await client.post(f"{base_url}/api/v1/locations/batch", headers=headers, json=payload)
            if resp.status_code == 201:
                data = resp.json()
                print(f"[{email}] seq={seq} ({lat:.5f},{lng:.5f}) inserted={data['inserted']} suggestions={len(data['geofence_suggestions'])}")
            else:
                print(f"[{email}] ping failed: {resp.status_code} {resp.text}")
            await asyncio.sleep(interval_sec)


async def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate DispatchLive riders along routes")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--riders", type=int, default=5)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--steps", type=int, default=20)
    args = parser.parse_args()

    corridors = [
        ((12.9716, 77.5946), (12.9784, 77.6408)),
        ((12.9352, 77.6245), (12.9698, 77.7499)),
        ((12.9900, 77.5520), (12.9279, 77.6271)),
        ((13.0358, 77.5970), (12.9716, 77.5946)),
        ((12.9141, 77.6387), (12.9611, 77.6387)),
    ]
    import os

    sim_password = os.getenv("RIDER_PASSWORD") or os.getenv("SEED_DEMO_PASSWORD") or ""
    if not sim_password:
        raise RuntimeError("Set RIDER_PASSWORD (or SEED_DEMO_PASSWORD) before running scripts/gps_simulator.py")

    tasks = []
    for i in range(1, min(args.riders, 10) + 1):
        start, end = corridors[(i - 1) % len(corridors)]
        tasks.append(
            simulate_rider(
                args.base_url,
                f"rider{i}@dispatchlive.local",
                sim_password,
                start,
                end,
                args.interval,
                args.steps,
            )
        )
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())
