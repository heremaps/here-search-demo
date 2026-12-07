###############################################################################
#
# Copyright (c) 2026 HERE Europe B.V.
#
# SPDX-License-Identifier: MIT
# License-Filename: LICENSE
#
###############################################################################


"""Keys and request parameters shared by everything that reads or writes the route cache."""


def departure_params(departure_time: str | None) -> dict:
    """Return the ``departureTime`` request parameter for *departure_time*, or nothing when it is ``None``."""
    return {"departureTime": departure_time} if departure_time else {}


def route_cache_key(kind: str, departure_time: str | None, *coordinates: float) -> tuple:
    """Return the key of a route in the shared route cache.

    The cached duration, length and polyline depend on the departure time (predictive
    traffic), so it is part of the key: a route fetched for one start time is never
    read back for another.

    :param kind: ``"route"``, ``"summary"`` or ``"via"``
    :param departure_time: the ``departureTime`` the route was requested with
    :param coordinates: the latitudes and longitudes of the route's waypoints, in order
    """
    return (kind, departure_time, *coordinates)
