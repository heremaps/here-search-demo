###############################################################################
#
# Copyright (c) 2026 HERE Europe B.V.
#
# SPDX-License-Identifier: MIT
# License-Filename: LICENSE
#
###############################################################################
"""Pure-geometry helpers for route operations.

``build_corridor`` computes a metre-accurate buffer polygon around a route
polyline using a local tangent-plane projection implemented with the Python
standard library, avoiding heavy ``numpy``/``pyproj`` runtime dependencies.
``simplify_polyline`` reduces a polyline to a maximum number of points using a
GEOS Douglas–Peucker simplification.
"""

import math
from array import array
from typing import Any, Sequence

from shapely import LineString
from shapely import get_coordinates, get_num_coordinates
from shapely import simplify as _shapely_simplify
from shapely.geometry import mapping  # noqa: F401 – re-exported for callers
from shapely.ops import transform

_Point = tuple[float | Any, float | Any] | tuple[float | Any, float | Any, float | Any]
_LatLon = tuple[float, float]
_EARTH_RADIUS_M = 6_371_000.0


def _build_flat_coord_array(points: Sequence[_LatLon]) -> array:
    """Pack ``[(x1, y1), ...]`` into a compact ``array('d')`` container."""

    flat = array(
        "d",
        (value for x, y in points for value in (float(x), float(y))),
    )
    return flat


def _pairs_from_flat(flat: array) -> list[_LatLon]:
    """Materialize ``array('d')`` coordinates back into ``[(x, y), ...]``."""
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat), 2)]


def _bbox_scale_from_flat(flat: array) -> float:
    """Return max(width, height) of the coordinate bounding box."""
    if len(flat) < 4:
        return 0.0

    min_x = max_x = flat[0]
    min_y = max_y = flat[1]
    for i in range(2, len(flat), 2):
        x = flat[i]
        y = flat[i + 1]
        if x < min_x:
            min_x = x
        elif x > max_x:
            max_x = x
        if y < min_y:
            min_y = y
        elif y > max_y:
            max_y = y
    return max(max_x - min_x, max_y - min_y)


def _local_metric_projectors(ref_lat: float, ref_lon: float):
    """Return forward/inverse local tangent-plane projectors.

    The forward projector maps ``(lon, lat)`` to local metres around a fixed
    reference point. The inverse projector maps local metres back to WGS84-like
    lon/lat coordinates.
    """
    cos_lat0 = math.cos(math.radians(ref_lat))
    cos_lat0 = max(cos_lat0, 1e-12)  # protect inverse projection near poles

    def to_local(lon: float, lat: float) -> tuple[float, float]:
        x = _EARTH_RADIUS_M * math.radians(lon - ref_lon) * cos_lat0
        y = _EARTH_RADIUS_M * math.radians(lat - ref_lat)
        return x, y

    def to_wgs84(x: float, y: float) -> tuple[float, float]:
        lon = ref_lon + math.degrees(x / (_EARTH_RADIUS_M * cos_lat0))
        lat = ref_lat + math.degrees(y / _EARTH_RADIUS_M)
        return lon, lat

    return to_local, to_wgs84


async def build_corridor(
    points: list[_Point],
    width: int,
):
    """Return a Shapely polygon that is a ``width``-metre buffer around the polyline.

    Parameters
    ----------
    points:
        Route points in ``(lat, lon)`` or ``(lat, lon, z)`` order.
    width:
        Buffer width in metres.
    """
    if not points:
        raise ValueError("points must not be empty")

    line = LineString((float(p[1]), float(p[0])) for p in points)

    ref_lat = float(line.centroid.y)
    ref_lon = float(line.centroid.x)
    to_local, to_wgs84 = _local_metric_projectors(ref_lat, ref_lon)
    line_local = LineString([to_local(lon, lat) for lon, lat in line.coords])
    buffer_local = line_local.buffer(width)
    return transform(to_wgs84, buffer_local)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two ``(lat, lon)`` points."""
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return _EARTH_RADIUS_M * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def nearest_waypoint_index(waypoints: Sequence[_LatLon], lat: float, lon: float) -> int:
    """Return the index of the waypoint closest to ``(lat, lon)`` (squared-distance proxy).

    The whole route is scanned, so on a route that passes twice near ``(lat, lon)`` the
    closer pass wins, and the earlier one on a tie.
    """
    best_idx = 0
    best_d2 = float("inf")
    for i, (wp_lat, wp_lon) in enumerate(waypoints):
        d2 = (lat - wp_lat) ** 2 + (lon - wp_lon) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_idx = i
    return best_idx


def elapsed_sec_at_position(spans: list, waypoints: list, lat: float, lon: float) -> float:
    """Return the elapsed seconds from the route start to the waypoint closest to ``(lat, lon)``.

    Each span dict must contain ``offset`` (int) and ``duration`` (float, seconds).
    Following the HERE Routing API convention, ``spans[i]['offset']`` is the index of the
    **first** waypoint of span *i*, so span *i* covers the waypoints up to
    ``spans[i + 1]['offset']`` (the last waypoint for the last span).
    """
    closest_idx = nearest_waypoint_index(waypoints, lat, lon)

    elapsed = 0.0
    last_index = len(waypoints) - 1
    for i, span in enumerate(spans):
        span_start = span["offset"]
        span_end = spans[i + 1]["offset"] if i + 1 < len(spans) else last_index
        if closest_idx <= span_end:
            span_width = span_end - span_start
            if span_width > 0:
                elapsed += span["duration"] * (closest_idx - span_start) / span_width
            return elapsed
        elapsed += span["duration"]
    return elapsed


def position_at_x_sec_ahead(spans: list, waypoints: list, elapsed: float, x_sec: float) -> tuple[float, float]:
    """Return the ``(lat, lon)`` that is ``x_sec`` seconds ahead of ``elapsed`` along the route.

    If the target is beyond the end of the route the final waypoint is returned.
    """
    if not waypoints:
        raise ValueError("waypoints must not be empty")

    target = elapsed + x_sec
    acc = 0.0
    last_index = len(waypoints) - 1
    for i, span in enumerate(spans):
        span_dur = span.get("duration", 0)
        span_len_m = span.get("length", 0)
        if acc + span_dur > target:
            fraction = (target - acc) / span_dur if span_dur > 0 else 0.0
            target_dist = span_len_m * fraction
            span_start = span["offset"]
            span_end = spans[i + 1]["offset"] if i + 1 < len(spans) else last_index
            pts = waypoints[span_start : span_end + 1]
            if len(pts) < 2:
                return pts[0] if pts else waypoints[-1]
            cum = 0.0
            for j in range(len(pts) - 1):
                lat1, lon1 = pts[j]
                lat2, lon2 = pts[j + 1]
                seg = haversine_m(lat1, lon1, lat2, lon2)
                if cum + seg >= target_dist:
                    seg_frac = (target_dist - cum) / seg if seg > 1e-9 else 0.0
                    return lat1 + (lat2 - lat1) * seg_frac, lon1 + (lon2 - lon1) * seg_frac
                cum += seg
            return pts[-1]
        acc += span_dur
    return waypoints[-1]


def route_window(spans: list, waypoints: list, lat: float, lon: float, x_sec: float) -> list[tuple[float, float]]:
    """Return the part of the route that is driven in the ``x_sec`` seconds after ``(lat, lon)``.

    The window starts at the waypoint closest to ``(lat, lon)`` and ends at the waypoint
    closest to the point ``x_sec`` seconds further along the route (see
    :func:`position_at_x_sec_ahead`), searched from the start of the window onward so a
    route passing twice near the same place is not cut short. It ends at the last
    waypoint when the route is shorter.
    """
    if not waypoints:
        return []
    start_idx = nearest_waypoint_index(waypoints, lat, lon)
    elapsed = elapsed_sec_at_position(spans, waypoints, lat, lon)
    end_lat, end_lon = position_at_x_sec_ahead(spans, waypoints, elapsed, x_sec)
    end_idx = min(
        range(start_idx, len(waypoints)),
        key=lambda i: (end_lat - waypoints[i][0]) ** 2 + (end_lon - waypoints[i][1]) ** 2,
    )
    return list(waypoints[start_idx : max(end_idx, start_idx + 1) + 1])


def _do_simplify_polyline(
    bbox_scale: float, iterations: int, line: LineString, max_points: int, points: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    eps_low, eps_high = 0.0, bbox_scale
    best_geo = None

    for _ in range(iterations):
        eps = (eps_low + eps_high) / 2
        simplified = _shapely_simplify(line, eps, preserve_topology=False)
        if get_num_coordinates(simplified) <= max_points:
            best_geo = simplified
            eps_high = eps
        else:
            eps_low = eps

    if best_geo is None:
        return points

    return [tuple(row) for row in get_coordinates(best_geo)]


def simplify_polyline(
    points: list[tuple[float, float]],
    max_points: int,
    iterations: int = 15,
) -> list[tuple[float, float]]:
    """Reduce ``points`` to at most ``max_points`` using GEOS Douglas–Peucker."""
    n = len(points)
    if n <= max_points:
        return points
    if max_points < 2:
        raise ValueError("max_points must be >= 2")

    flat = _build_flat_coord_array(points)
    line = LineString(_pairs_from_flat(flat))
    bbox_scale = _bbox_scale_from_flat(flat)

    return _do_simplify_polyline(bbox_scale, iterations, line, max_points, points)
