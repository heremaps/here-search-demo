###############################################################################
#
# Copyright (c) 2026 HERE Europe B.V.
#
# SPDX-License-Identifier: MIT
# License-Filename: LICENSE
#
###############################################################################

from unittest.mock import AsyncMock, MagicMock

import pytest
from flexpolyline import encode as fp_encode

from here_search_demo.ranking import RankingMode
from here_search_demo.route_engine import RouteEngine, parse_departure_time, shift_departure_time
from here_search_demo.widgets.route_geometry import route_window


@pytest.fixture
def mock_credentials():
    creds = MagicMock()
    creds.token = "test-token"
    creds.atoken = AsyncMock(return_value="test-token")
    return creds


@pytest.fixture
def engine(mock_credentials):
    return RouteEngine(credentials=mock_credentials)


def test_route_engine_initial_state(engine):
    assert engine.start_position is None
    assert engine.stop_position is None
    assert engine.current_position is None
    assert engine.future_position is None
    assert engine.width == 100
    assert engine.mins_from_pos == 0
    assert engine.ranking_mode == RankingMode()
    assert engine.route_flexpolyline is None
    assert engine.search_flexpolyline is None
    assert engine.route_summary_length is None
    assert engine.waypoints_count is None
    assert engine.has_route is False


def test_route_engine_search_at_position_prefers_future(engine):
    engine.current_position = (48.8, 2.3)
    engine.future_position = (49.1, 2.7)

    assert engine.search_at_position == (49.1, 2.7)


def test_route_engine_search_at_position_falls_back_to_current(engine):
    engine.current_position = (48.8, 2.3)
    engine.future_position = None

    assert engine.search_at_position == (48.8, 2.3)


def test_route_engine_all_along_and_travel_time_options(engine):
    assert engine.all_along is False
    assert engine.minimal_detour is False

    engine.all_along = True
    engine.minimal_detour = True

    assert engine.all_along is True
    assert engine.minimal_detour is True
    assert engine.ranking_mode.server_ranking == "excursionDistance"
    assert engine.ranking_mode.needs_client_rerank is True


def test_route_engine_build_flexpolyline_short_route(engine):
    points = [(48.8, 2.3), (48.9, 2.4)]
    raw = fp_encode(points)

    engine.build_flexpolyline(raw, points)

    assert engine.search_flexpolyline == raw
    assert engine.route_flexpolyline is not None


@pytest.mark.asyncio
async def test_route_engine_update_route_attributes_caches_and_counts_calls(engine):
    route_response = {
        "routes": [
            {
                "sections": [
                    {
                        "polyline": fp_encode([(48.8, 2.3), (48.9, 2.4)]),
                        "summary": {"length": 12345},
                        "spans": [],
                    }
                ]
            }
        ]
    }

    calls = []
    engine.on_routing_request = lambda: calls.append("routing")
    engine.start_position = (48.8, 2.3)
    engine.stop_position = (48.9, 2.4)
    engine._retrieve_route = AsyncMock(return_value=route_response)

    first = await engine.update_route_attributes()
    second = await engine.update_route_attributes()

    assert first["route_summary_length"] == 12345
    assert second["route_summary_length"] == 12345
    assert calls == ["routing"]
    engine._retrieve_route.assert_awaited_once()


@pytest.mark.asyncio
async def test_route_engine_uses_injected_retrieve_callable(mock_credentials):
    route_response = {
        "routes": [
            {
                "sections": [
                    {
                        "polyline": fp_encode([(48.8, 2.3), (48.9, 2.4)]),
                        "summary": {"length": 12345},
                        "spans": [],
                    }
                ]
            }
        ]
    }
    retrieve = AsyncMock(return_value=route_response)
    engine = RouteEngine(credentials=mock_credentials, retrieve_route_fn=retrieve)
    engine.start_position = (48.8, 2.3)
    engine.stop_position = (48.9, 2.4)

    await engine.update_route_attributes()

    retrieve.assert_awaited_once()


@pytest.mark.asyncio
async def test_route_engine_update_route_attributes_aggregates_multiple_sections(engine):
    route_response = {
        "routes": [
            {
                "sections": [
                    {
                        "polyline": fp_encode([(48.8, 2.3), (48.9, 2.4)]),
                        "summary": {"length": 1000, "duration": 60},
                        "spans": [{"offset": 1, "duration": 60}],
                    },
                    {
                        "polyline": fp_encode([(48.9, 2.4), (49.0, 2.5)]),
                        "summary": {"length": 500, "duration": 30},
                        "spans": [{"offset": 1, "duration": 30}],
                    },
                ]
            }
        ]
    }

    engine.start_position = (48.8, 2.3)
    engine.stop_position = (49.0, 2.5)
    engine._retrieve_route = AsyncMock(return_value=route_response)

    result = await engine.update_route_attributes()

    assert result["route_summary_length"] == 1500
    assert result["waypoints"] == [(48.8, 2.3), (48.9, 2.4), (49.0, 2.5)]
    assert result["spans"] == [{"offset": 1, "duration": 60}, {"offset": 2, "duration": 30}]
    assert engine.waypoints_count == 3
    assert engine.route_flexpolyline == fp_encode([(48.8, 2.3), (48.9, 2.4), (49.0, 2.5)])


def test_route_engine_module_is_headless():
    import inspect

    source = inspect.getsource(RouteEngine)
    assert "ipyleaflet" not in source
    assert "ipywidgets" not in source


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, None),
        ("", None),
        ("  now ", None),
        ("ANY", "any"),
        ("2026-12-07T08:00", "2026-12-07T08:00:00"),
        ("2026-12-07T08:00:30+01:00", "2026-12-07T08:00:30+01:00"),
        ("2026-12-07T07:00:00Z", "2026-12-07T07:00:00+00:00"),
    ],
)
def test_parse_departure_time(text, expected):
    assert parse_departure_time(text) == expected


def test_parse_departure_time_rejects_other_text():
    with pytest.raises(ValueError):
        parse_departure_time("tomorrow")


def test_shift_departure_time():
    assert shift_departure_time("2026-12-07T08:00:00+01:00", 90 * 60) == "2026-12-07T09:30:00+01:00"
    assert shift_departure_time("2026-12-07T23:59:00", 120.4) == "2026-12-08T00:01:00"
    assert shift_departure_time(None, 600) is None
    assert shift_departure_time("any", 600) == "any"


def test_set_departure_time_clears_route_cache_only_on_change(engine):
    assert engine.departure_time is None
    engine._route_cache[("route", None, 1, 2, 3, 4)] = {"waypoints": []}
    engine._current_waypoints = [(1.0, 2.0)]
    engine._cached_spans = [{"offset": 0, "duration": 10}]

    assert engine.set_departure_time(None) is False
    assert engine._route_cache

    assert engine.set_departure_time("2026-12-07T08:00:00") is True
    assert engine.departure_time == "2026-12-07T08:00:00"
    assert engine._route_cache == {}
    assert engine._current_waypoints is None
    assert engine._cached_spans is None


def test_departure_time_survives_route_removal(engine):
    engine.set_departure_time("any")
    engine._init_route_attributes()
    assert engine.departure_time == "any"


def test_departure_time_at_adds_driving_time_to_position(engine):
    engine.set_departure_time("2026-12-07T08:00:00+01:00")
    assert engine.departure_time_at((52.0, 13.0)) == "2026-12-07T08:00:00+01:00"  # no route yet

    engine._current_waypoints = [(52.0, 13.0), (52.1, 13.0), (52.2, 13.0)]
    engine._cached_spans = [{"offset": 0, "duration": 600}, {"offset": 1, "duration": 1200}]
    assert engine.departure_time_at((52.0, 13.0)) == "2026-12-07T08:00:00+01:00"
    assert engine.departure_time_at((52.1, 13.0)) == "2026-12-07T08:10:00+01:00"
    assert engine.departure_time_at((52.2, 13.0)) == "2026-12-07T08:30:00+01:00"

    engine.departure_time = None
    assert engine.departure_time_at((52.2, 13.0)) is None


# Five waypoints one span each: 10 minutes per span, 40 minutes in total.
_WINDOW_WAYPOINTS = [(52.0, 13.0), (52.1, 13.0), (52.2, 13.0), (52.3, 13.0), (52.4, 13.0)]
_WINDOW_SPANS = [{"offset": i, "duration": 600, "length": 11_000} for i in range(4)]


def test_route_window_covers_the_minutes_after_the_position():
    assert route_window(_WINDOW_SPANS, _WINDOW_WAYPOINTS, 52.1, 13.0, 20 * 60) == _WINDOW_WAYPOINTS[1:4]
    # Past the destination: the window ends at the last waypoint.
    assert route_window(_WINDOW_SPANS, _WINDOW_WAYPOINTS, 52.2, 13.0, 60 * 60) == _WINDOW_WAYPOINTS[2:]
    # A window shorter than one span still holds two points.
    assert route_window(_WINDOW_SPANS, _WINDOW_WAYPOINTS, 52.0, 13.0, 60) == _WINDOW_WAYPOINTS[:2]
    assert route_window(_WINDOW_SPANS, [], 52.0, 13.0, 60) == []


def _engine_with_window_route(engine):
    engine._current_waypoints = list(_WINDOW_WAYPOINTS)
    engine._cached_spans = list(_WINDOW_SPANS)
    engine.build_flexpolyline(fp_encode(_WINDOW_WAYPOINTS), _WINDOW_WAYPOINTS)
    engine.set_current_position(_WINDOW_WAYPOINTS[0])
    return engine


def test_within_mins_trims_search_corridor(engine):
    engine = _engine_with_window_route(engine)
    full = engine.search_flexpolyline
    assert engine.search_waypoints == _WINDOW_WAYPOINTS

    engine.set_within_mins(20)
    assert engine.search_waypoints == _WINDOW_WAYPOINTS[:3]
    assert engine.search_flexpolyline == fp_encode(_WINDOW_WAYPOINTS[:3])
    assert engine.route_flexpolyline == fp_encode(_WINDOW_WAYPOINTS)  # the drawn route is unchanged

    engine.set_within_mins(None)
    assert engine.search_waypoints == _WINDOW_WAYPOINTS
    assert engine.search_flexpolyline == full


def test_within_mins_window_follows_min_from_pos(engine):
    engine = _engine_with_window_route(engine)
    engine.set_within_mins(10)
    engine.set_mins_from_pos(20)
    assert engine.search_at_position == _WINDOW_WAYPOINTS[2]
    assert engine.search_waypoints == _WINDOW_WAYPOINTS[2:4]


def test_within_mins_window_survives_width_change(engine):
    engine = _engine_with_window_route(engine)
    engine.set_within_mins(10)
    engine.build_flexpolyline(fp_encode(_WINDOW_WAYPOINTS), _WINDOW_WAYPOINTS)
    assert engine.search_waypoints == _WINDOW_WAYPOINTS[:2]


def _one_section_route(points, length):
    return {"routes": [{"sections": [{"polyline": fp_encode(points), "summary": {"length": length}, "spans": []}]}]}


@pytest.mark.asyncio
async def test_route_cache_keys_include_departure_time(engine):
    engine.start_position = (48.8, 2.3)
    engine.stop_position = (48.9, 2.4)
    engine.set_departure_time("2026-12-07T08:00:00")
    engine._retrieve_route = AsyncMock(return_value=_one_section_route([(48.8, 2.3), (48.9, 2.4)], 100))

    await engine.update_route_attributes()

    assert set(engine._route_cache) == {
        ("route", "2026-12-07T08:00:00", 48.8, 2.3, 48.9, 2.4),
        ("summary", "2026-12-07T08:00:00", 48.8, 2.3, 48.9, 2.4),
    }


@pytest.mark.asyncio
async def test_older_route_fetch_finishing_last_does_not_publish(engine):
    """A fetch for a previous departure time that finishes after the newer one is ignored."""
    import asyncio

    from here_search_demo.route_engine import RouteSuperseded

    engine.start_position = (48.8, 2.3)
    engine.stop_position = (48.9, 2.4)
    old_done, new_done = asyncio.Event(), asyncio.Event()
    responses = {
        "08:00": (old_done, _one_section_route([(48.8, 2.3), (48.85, 2.35), (48.9, 2.4)], 111)),
        "09:00": (new_done, _one_section_route([(48.8, 2.3), (48.9, 2.4)], 222)),
    }

    async def retrieve(start_position, stop_position, credentials=None):
        done, response = responses[engine_departure.pop(0)]
        await done.wait()
        return response

    engine_departure = []
    engine._retrieve_route = retrieve

    engine.set_departure_time("2026-12-07T08:00:00")
    engine_departure.append("08:00")
    old = asyncio.create_task(engine.update_route_attributes())
    await asyncio.sleep(0)

    engine.set_departure_time("2026-12-07T09:00:00")
    engine_departure.append("09:00")
    new = asyncio.create_task(engine.update_route_attributes())
    await asyncio.sleep(0)

    new_done.set()
    assert (await new)["route_summary_length"] == 222
    old_done.set()
    with pytest.raises(RouteSuperseded):
        await old

    assert engine.route_summary_length == 222
    assert engine.waypoints_count == 2
