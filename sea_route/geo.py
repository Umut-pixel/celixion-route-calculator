from __future__ import annotations

import math

EARTH_RADIUS_NM = 3440.065


def great_circle_nm(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(math.sqrt(h))


def _bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return math.atan2(y, x)


def foot_on_arc(
    point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> tuple[tuple[float, float], float] | None:
    """The place on the great-circle arc a -> b nearest to the point, and how many nautical miles along the arc
    it lies. None when that place is `a` itself: the point is level with `a` or behind it."""
    arc = great_circle_nm(a, b) / EARTH_RADIUS_NM
    out = great_circle_nm(a, point) / EARTH_RADIUS_NM
    if arc == 0 or out == 0:
        return None
    course = _bearing(a, b)
    turn = _bearing(a, point) - course
    if math.cos(turn) <= 0:
        return None
    across = math.asin(max(-1.0, min(1.0, math.sin(out) * math.sin(turn))))
    along = min(math.acos(max(-1.0, min(1.0, math.cos(out) / math.cos(across)))), arc)
    if along <= 0:
        return None
    lon1, lat1 = math.radians(a[0]), math.radians(a[1])
    lat = math.asin(math.sin(lat1) * math.cos(along) + math.cos(lat1) * math.sin(along) * math.cos(course))
    # Counted from a's own longitude, so the place stays on the same turn of the world as the arc.
    lon = lon1 + math.atan2(
        math.sin(course) * math.sin(along) * math.cos(lat1), math.cos(along) - math.sin(lat1) * math.sin(lat)
    )
    return (math.degrees(lon), math.degrees(lat)), along * EARTH_RADIUS_NM
