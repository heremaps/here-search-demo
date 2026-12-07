###############################################################################
#
# Copyright (c) 2026 HERE Europe B.V.
#
# SPDX-License-Identifier: MIT
# License-Filename: LICENSE
#
###############################################################################

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

from flexpolyline import decode, encode

from here_search_demo.auth import Credentials
from here_search_demo.http import HTTPSession
from here_search_demo.ranking import RankingMode
from here_search_demo.route_cache import departure_params, route_cache_key
from here_search_demo.routing_api import RoutingAPI
from here_search_demo.widgets.route_geometry import (
    elapsed_sec_at_position,
    position_at_x_sec_ahead,
    route_window,
    simplify_polyline,
)


class RouteSuperseded(Exception):
    """A route fetch finished after its start, stop or departure time changed; its result is not published."""


def parse_departure_time(text: str | None) -> str | None:
    """Return *text* as a Routing API ``departureTime`` value.

    * empty, ``None`` or ``"now"``: ``None``, the API then uses the current time
    * ``"any"``: ``"any"``, no time-dependent traffic
    * an ISO 8601 date-time, with or without UTC offset: the same instant as an
      RFC 3339 string to the second. Without an offset the API reads it as the
      local time at the route origin.

    :param text: the user input
    :return: the ``departureTime`` value, or ``None``
    :raises ValueError: when *text* is neither a keyword nor an ISO 8601 date-time
    """
    value = (text or "").strip()
    if not value or value.lower() == "now":
        return None
    if value.lower() == "any":
        return "any"
    return datetime.fromisoformat(value).isoformat(timespec="seconds")


def shift_departure_time(departure_time: str | None, seconds: float) -> str | None:
    """Return *departure_time* moved *seconds* later.

    ``None`` (current time) and ``"any"`` are returned unchanged.
    """
    if departure_time is None or departure_time == "any" or not seconds:
        return departure_time
    shifted = datetime.fromisoformat(departure_time) + timedelta(seconds=round(seconds))
    return shifted.isoformat(timespec="seconds")


class RouteEngine:
    """Head-agnostic route state and routing retrieval service.

    This class intentionally has no widget dependencies. It stores route/ranking
    state, computes derived search context, manages route cache, and retrieves
    route geometry through :class:`~here_search_demo.routing_api.RoutingAPI`.
    """

    route_return_fields = ("polyline", "summary")
    route_spans = ("duration", "dynamicSpeedInfo", "length")
    max_waypoints_count = 2000

    def __init__(
        self,
        credentials: Credentials,
        *,
        routing_api: RoutingAPI | None = None,
        on_routing_request=None,
        route_cache: dict | None = None,
        width: int = 100,
        retrieve_route_fn: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        self.credentials = credentials
        self.routing_api = routing_api or RoutingAPI(credentials=credentials)
        self.on_routing_request = on_routing_request
        self._route_cache = route_cache if route_cache is not None else {}
        self._default_width = width
        self._retrieve_route = retrieve_route_fn or self.retrieve_route
        # A trip setting, not route state: it survives "remove route".
        self.departure_time: str | None = None
        self._init_route_attributes()

    def _init_route_attributes(self) -> None:
        self.has_route = False
        self.start_position: tuple[float, float] | None = None
        self.stop_position: tuple[float, float] | None = None
        self.current_position: tuple[float, float] | None = None
        self.future_position: tuple[float, float] | None = None
        self.width = self._default_width
        self.mins_from_pos: int = 0
        self.within_mins: int = 0
        self.ranking_mode = RankingMode()
        self.route_flexpolyline: str | None = None
        self.search_flexpolyline: str | None = None
        # Search corridor of the whole route, before any "within min" window.
        self._full_search_flexpolyline: str | None = None
        self.search_waypoints: list[tuple[float, float]] | None = None
        self.waypoints_count: int | None = None
        self.route_summary_length: int | None = None
        self._current_waypoints: list | None = None
        self._cached_spans: list | None = None

    @property
    def all_along(self) -> bool:
        return self.ranking_mode.all_along

    @all_along.setter
    def all_along(self, value: bool) -> None:
        self.ranking_mode = RankingMode(all_along=value, travel_time=self.ranking_mode.travel_time)

    @property
    def minimal_detour(self) -> bool:
        return self.ranking_mode.travel_time

    @minimal_detour.setter
    def minimal_detour(self, value: bool) -> None:
        self.ranking_mode = RankingMode(all_along=self.ranking_mode.all_along, travel_time=value)

    @property
    def search_at_position(self) -> tuple[float, float] | None:
        return self.future_position or self.current_position

    @property
    def current_waypoints(self) -> list[tuple[float, float]] | None:
        return self._current_waypoints

    def set_route_start(self, latlon: tuple[float, float]) -> None:
        self.start_position = latlon
        self._current_waypoints = None
        self._cached_spans = None

    def set_route_stop(self, latlon: tuple[float, float]) -> None:
        self.stop_position = latlon
        self._current_waypoints = None
        self._cached_spans = None

    def set_current_position(self, latlon: tuple[float, float] | None) -> None:
        self.current_position = latlon
        self._apply_mins_from_pos()

    def set_mins_from_pos(self, mins: int | None) -> None:
        self.mins_from_pos = mins or 0
        self._apply_mins_from_pos()

    def set_within_mins(self, mins: int | None) -> None:
        """Limit the search corridor to the *mins* driving minutes after the search position.

        ``None`` or ``0`` searches up to the destination.
        """
        self.within_mins = mins or 0
        self._apply_within_mins()

    def set_route_width(self, width: int | None) -> None:
        self.width = width

    def set_departure_time(self, departure_time: str | None) -> bool:
        """Set the route start time used for predictive traffic.

        Cached routes are keyed by their departure time, so they are never read
        back for another one; a change still empties the shared route cache, which
        holds only routes of the previous start time, and drops the current route
        geometry. The caller fetches the route again; a fetch still running for the
        previous start time raises :class:`RouteSuperseded` instead of publishing.

        :param departure_time: a ``departureTime`` value, see :func:`parse_departure_time`
        :return: ``True`` when the value changed
        """
        if departure_time == self.departure_time:
            return False
        self.departure_time = departure_time
        self._route_cache.clear()
        self._current_waypoints = None
        self._cached_spans = None
        return True

    def departure_time_at(self, position: tuple[float, float] | None) -> str | None:
        """Return the time the car passes *position*, as a ``departureTime`` value.

        It is the route start time plus the driving time from the route start to
        *position*, read from the route spans. Detour routes that start at the
        search position use it, so that their traffic is the traffic at the time
        the car gets there. ``None`` and ``"any"`` are returned unchanged.
        """
        if position is None or not self._cached_spans or not self._current_waypoints:
            return self.departure_time
        elapsed = elapsed_sec_at_position(self._cached_spans, self._current_waypoints, *position)
        return shift_departure_time(self.departure_time, elapsed)

    def _apply_mins_from_pos(self) -> None:
        self.future_position = None
        if (
            self.current_position is not None
            and (self.mins_from_pos or 0) > 0
            and self._cached_spans
            and self._current_waypoints
        ):
            elapsed = elapsed_sec_at_position(self._cached_spans, self._current_waypoints, *self.current_position)
            self.future_position = position_at_x_sec_ahead(
                self._cached_spans, self._current_waypoints, elapsed, self.mins_from_pos * 60
            )
        # The "within min" window starts at the search position, which may have moved.
        self._apply_within_mins()

    def _apply_within_mins(self) -> None:
        """Set ``search_flexpolyline`` and ``search_waypoints`` to the "within min" window.

        Without a window, or before the route and the search position are known, both
        cover the whole route.
        """
        position = self.search_at_position
        if (self.within_mins or 0) > 0 and position and self._cached_spans and self._current_waypoints:
            window = route_window(self._cached_spans, self._current_waypoints, *position, self.within_mins * 60)
            self.search_waypoints = window
            if len(window) > RouteEngine.max_waypoints_count:
                window = simplify_polyline(window, RouteEngine.max_waypoints_count)
            self.search_flexpolyline = encode(window)
            return
        self.search_waypoints = self._current_waypoints
        if self._full_search_flexpolyline is not None:
            self.search_flexpolyline = self._full_search_flexpolyline

    def build_flexpolyline(self, flexpolyline: str, waypoints: list[tuple[float, float]]) -> None:
        self.route_flexpolyline = encode(waypoints)
        if len(waypoints) > RouteEngine.max_waypoints_count:
            simplified_waypoints = simplify_polyline(waypoints, RouteEngine.max_waypoints_count)
            flexpolyline = encode(simplified_waypoints)
        self._full_search_flexpolyline = flexpolyline
        self.search_flexpolyline = flexpolyline
        self._apply_within_mins()

    async def update_route_attributes(self) -> dict:
        if self.start_position is None or self.stop_position is None:
            raise ValueError("start_position and stop_position must be set before update_route_attributes()")

        start_lat, start_lon = self.start_position
        stop_lat, stop_lon = self.stop_position
        departure_time = self.departure_time
        request = (self.start_position, self.stop_position, departure_time)
        cache_key = route_cache_key("route", departure_time, start_lat, start_lon, stop_lat, stop_lon)
        if cache_key not in self._route_cache:
            route = await self._retrieve_route(
                start_position=self.start_position,
                stop_position=self.stop_position,
                credentials=self.credentials,
            )
            if self.on_routing_request is not None:
                self.on_routing_request()

            all_sections: list[dict[str, Any]] = []
            for route_item in route.get("routes", []):
                all_sections.extend(route_item.get("sections", []))
            if not all_sections:
                raise ValueError("Routing response does not contain any route sections")

            previous_point = None
            waypoints: list[tuple[float, float]] = []
            section_polylines: list[str] = []
            spans: list[dict[str, Any]] = []
            offset_base = 0
            total_length: int | None = None
            total_duration: int | None = None

            for section in all_sections:
                polyline = section.get("polyline")
                if not polyline:
                    continue
                points = decode(polyline)
                if not points:
                    continue

                skip_first = 1 if previous_point is not None and points[0] == previous_point else 0
                section_points = points[skip_first:]
                if not section_points:
                    continue

                section_polylines.append(polyline)
                waypoints.extend(section_points)

                for span in section.get("spans", []):
                    span_copy = dict(span)
                    if "offset" in span_copy and span_copy["offset"] is not None:
                        # The point dropped as a duplicate stays reachable at
                        # ``offset_base - skip_first``, so rebase from there.
                        span_copy["offset"] = max(0, offset_base - skip_first + int(span_copy["offset"]))
                    spans.append(span_copy)

                summary = section.get("summary", {})
                if summary.get("length") is not None:
                    total_length = (total_length or 0) + int(summary["length"])
                if summary.get("duration") is not None:
                    total_duration = (total_duration or 0) + int(summary["duration"])

                offset_base += len(section_points)
                previous_point = points[-1]

            if not waypoints:
                raise ValueError("Routing response sections do not contain route polyline points")

            route_flexpolyline = section_polylines[0] if len(section_polylines) == 1 else encode(waypoints)
            self._route_cache[cache_key] = {
                "flexpolyline_raw": route_flexpolyline,
                "waypoints": waypoints,
                "route_summary_length": total_length,
                "spans": spans,
            }
            # Pre-populate the summary key so DetourRanker reuses this fetch
            # when at_pos == start_position (the common default).
            self._route_cache[route_cache_key("summary", departure_time, start_lat, start_lon, stop_lat, stop_lon)] = (
                total_duration,
                total_length,
                route_flexpolyline,
            )

            if request != (self.start_position, self.stop_position, self.departure_time):
                # The start, stop or departure time changed while this route was fetched: a newer
                # fetch publishes the current route. The response stays cached under its own key.
                raise RouteSuperseded()

        cached = self._route_cache[cache_key]
        self._current_waypoints = cached["waypoints"]
        self.waypoints_count = len(cached["waypoints"])
        self.route_summary_length = cached["route_summary_length"]
        self._cached_spans = cached.get("spans", [])
        self.build_flexpolyline(cached["flexpolyline_raw"], cached["waypoints"])
        self.has_route = True
        return cached

    async def retrieve_route(self, start_position, stop_position, credentials=None) -> Any:  # pragma: no cover
        # Runtime HTTP/browser-token path is validated in integration environments; unit tests inject mocks.
        async with HTTPSession() as session:
            response = await self.routing_api.routes(
                session=session,
                origin=start_position,
                destination=stop_position,
                return_fields=type(self).route_return_fields,
                spans=type(self).route_spans,
                **departure_params(self.departure_time),
            )
        return response.data
