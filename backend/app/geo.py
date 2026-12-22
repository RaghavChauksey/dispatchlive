import math


def haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def estimate_eta_minutes(lat1: float, lng1: float, lat2: float, lng2: float, speed_kmh: float = 25.0) -> int:
    dist_km = haversine_meters(lat1, lng1, lat2, lng2) / 1000.0
    if speed_kmh <= 0:
        speed_kmh = 25.0
    return max(1, int(round((dist_km / speed_kmh) * 60.0)))
