import math

CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai", "poona": "Pune"}

SERVICE_RADIUS_KM = 40


def normalise_city(value: str) -> str:
    key = " ".join(value.split()).lower()
    for city in CITY_CENTRES:
        if key == city.lower():
            return city
    if key in _ALIASES:
        return _ALIASES[key]
    raise ValueError(f"Twiggy delivers in {', '.join(CITY_CENTRES)}")


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Haversine distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(a))


def travel_minutes(km: float, speed_kmph: float) -> float:
    return km / speed_kmph * 60
