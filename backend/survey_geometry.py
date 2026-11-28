import math
from typing import List, Dict, Tuple

EARTH_RADIUS_M = 6378137.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _polygon_area(points: List[Tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    area = 0.0
    for index, point in enumerate(points):
        next_point = points[(index + 1) % len(points)]
        area += point[0] * next_point[1] - next_point[0] * point[1]
    return abs(area) / 2.0


def _route_distance(points: List[Tuple[float, float]]) -> float:
    distance = 0.0
    for start, end in zip(points, points[1:]):
        distance += math.hypot(end[0] - start[0], end[1] - start[1])
    return distance


def _rotate_point(point: Tuple[float, float], angle_rad: float) -> Tuple[float, float]:
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    x, y = point
    return x * cos_a - y * sin_a, x * sin_a + y * cos_a


def _line_intervals_at_y(points: List[Tuple[float, float]], y: float) -> List[Tuple[float, float]]:
    intersections = []
    for index, start in enumerate(points):
        end = points[(index + 1) % len(points)]
        x1, y1 = start
        x2, y2 = end
        if abs(y2 - y1) < 1e-9:
            continue
        if (y1 <= y < y2) or (y2 <= y < y1):
            ratio = (y - y1) / (y2 - y1)
            intersections.append(x1 + ratio * (x2 - x1))

    intersections.sort()
    intervals = []
    for left, right in zip(intersections[0::2], intersections[1::2]):
        if right - left > 0.5:
            intervals.append((left, right))
    return intervals


def _centroid_latlon(points: List[Dict]) -> Tuple[float, float]:
    return (
        sum(float(point["lat"]) for point in points) / len(points),
        sum(float(point["lon"]) for point in points) / len(points),
    )


def _latlon_to_local(lat: float, lon: float, origin_lat: float, origin_lon: float) -> Tuple[float, float]:
    lat_rad = math.radians(origin_lat)
    x = math.radians(lon - origin_lon) * EARTH_RADIUS_M * math.cos(lat_rad)
    y = math.radians(lat - origin_lat) * EARTH_RADIUS_M
    return x, y


def _local_to_latlon(x: float, y: float, origin_lat: float, origin_lon: float) -> Tuple[float, float]:
    lat = origin_lat + math.degrees(y / EARTH_RADIUS_M)
    lon = origin_lon + math.degrees(x / (EARTH_RADIUS_M * math.cos(math.radians(origin_lat))))
    return lat, lon
