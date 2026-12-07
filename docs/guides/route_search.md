---
hide-toc: true
---

# Search Along the Route

The widget supports searching for places along a road corridor, optionally
reranking results by actual driving time using the HERE Routing API.
This page explains how to set up a route, choose a ranking mode, and read
the result button titles.

For a hands-on, code-level walkthrough of the same feature, see the notebooks
[RouteEngine](../tutorials/route/high-level/ch_hl_route_1_engine.md),
[DetourRanker](../tutorials/route/high-level/ch_hl_route_2_detour.md) and
[Detour Map](../tutorials/route/high-level/ch_hl_route_3_render.md) pages.

To add the same feature to an application built on its own route, ranking and map classes,
see [Routing Client](../tutorials/route/ch_route_1_api.md),
[Detour Re-ranking](../tutorials/route/ch_route_4_detour.md) and
[Detours Rendering](../tutorials/route/ch_route_5_render.md), which build it on
the `RoutingAPI` client alone, plus
[Polyline Simplification](../tutorials/route/ch_route_2_simplify.md) and
[Ahead On The Route](../tutorials/route/ch_route_3_ahead.md) for the corridor
polyline budget and the *minutes from position* setting.

---

## Setting up a route

Long-press anywhere on the map to open the route pop-up.  Use the drop-down
to assign the role of each tap:

| Action | Effect |
|--------|--------|
| **route start** | Sets the route origin |
| **route stop** | Sets the route destination |
| **pos on route** | Sets your current position on the route (`at`) |
| **remove route** | Clears all route data and returns to normal search |

Once both **start** and **stop** are set the app calls the HERE Routing API,
draws the road corridor on the map, and encodes it as a
[Flexible Polyline](https://github.com/heremaps/flexible-polyline) that is
appended to every subsequent search request.

### width

The **width** text field (in metres) controls the half-width of the search
corridor.  Changing the value re-draws the corridor immediately; the new
width takes effect on the next search submission.

For the exact simplification equations, see the
[Route math appendix](../reference/route_math.md) or its
[code counterpart](../reference/route_code.md).

### min from pos

The **min from pos** text field shifts the search centre forward along the
route by the given number of minutes of driving time from the **pos on route**
anchor.

In plain terms, the app first figures out how long into the trip your selected
**pos on route** point is by adding the durations of all route spans before the
span where your car would be. For that current span, it adds only a proportional
part of the span duration (based on how far through that span you are), then
adds the minutes you entered and finds the matching point further ahead on the
same route as the new search centre.

| Field value | Search centre used |
|-------------|--------------------|
| *(empty)* | The exact **pos on route** position |
| `N` | The point N driving-minutes ahead of **pos on route** along the route |

**How it works:**

1. When the user sets **pos on route** that position is saved as the
   *origin anchor* (`_origin_at_position`).
2. Entering a number in **min from pos** computes the elapsed driving time
   from the route start to the origin anchor (by walking the span data
   returned by the Routing API), adds `N × 60` seconds, then interpolates
   the exact geographic position at that new elapsed time along the polyline.
3. The `at` marker on the map moves to that future position, which becomes
   the search centre for all subsequent queries.
4. Changing the value always re-computes from the same origin anchor, so
   you can freely adjust N without sliding further and further along the
   route.  Only moving **pos on route** resets the anchor.
5. When a new route is drawn any active **min from pos** offset is
   automatically reapplied.

For how the anchor time and the future position are computed, see the
[Route math appendix](../reference/route_math.md) or its
[code counterpart](../reference/route_code.md).

> **Example:** You are at kilometre 0 of your route.  You set **pos on route**
> there and type `45` in **min from pos**.  The search centre jumps to the
> point you will reach in 45 minutes, and the search corridor is trimmed to
> start from that future position.

### within min

The **within min** text field limits the search to the next N driving
minutes of the route after the search centre, that is after **pos on route**
moved by **min from pos**. With **min from pos** `30` and **within min** `30`,
results come from the stretch driven between 30 and 60 minutes from your
position.

![min from pos moves the search centre 30 minutes ahead; within min keeps the next 30 minutes of route, split in two slices of at least 20 km with all along](../route_window.svg)

In the drawing, the 30-minute window is about 45&nbsp;km at motorway speed,
so with **all along** it is searched as 2 slices of at least 20&nbsp;km (see
*Spreading results across the whole remaining route* below).
Without **all along**, or for a window shorter than 40&nbsp;km, it is one
corridor call. The greyed parts of the route are not searched.

| Field value | Search corridor |
|-------------|-----------------|
| *(empty)* | From the search centre up to the destination |
| `N` | From the search centre to the point N driving minutes further along the route |

The app reads the driving time at each route point from the route spans, the
same data **min from pos** uses, and sends the Search API only the corridor
of that stretch. Results therefore lie beside that stretch, within the corridor
**width**. That limits where a place is, not how long it takes to reach it: a
place beside the 19th minute may need a few more minutes to leave the road.

When **travel time** is on, results that take more than N minutes to reach
from the search centre (`dur_to`) are dropped as well, so fewer results than
requested can be shown.

It combines with **all along**: results are then spread across the window
instead of the whole remaining route, and the window is split into slices
only when it is long enough (more than 1&nbsp;km per result, slices of at
least 20&nbsp;km).

No extra API call is made. Changing the value clears the displayed results.

### depart

The **depart** text field sets when the trip starts, so that routes use
the HERE Routing API's predictive traffic for that time instead of the
traffic of right now. It is sent as the `departureTime` parameter.

| Field value | Traffic used |
|-------------|--------------|
| *(empty)* or `now` | Current traffic (the API default) |
| ISO date-time, e.g. `2026-12-07T08:00` | Predicted traffic at that time. Without a UTC offset (`+01:00`, `Z`) the time is read as local time at the route start |
| `any` | No time-dependent traffic |

Text that is not one of these values is ignored and the previous value is kept.

Changing the value fetches the route again, because span durations, and
therefore the **min from pos** future position, depend on traffic. Each
**travel time** detour route starts at the search position, so it departs at
the trip start plus the driving time to that position: with `08:00` and
**min from pos** `45`, detours are computed for about 08:45. The value is kept
when the route is removed.

> **Example:** Rotterdam → Amsterdam takes about 71 minutes when leaving on a
> Monday at 08:00, and about 50 minutes at 03:00.

> **Note:** `with=recommendPlaces` is automatically disabled whenever a route
> is active because the two features are mutually exclusive in the Search API.
> The 100-result backend limit that `recommendPlaces` requires is therefore
> also not requested.

---

## Ranking modes

Two checkboxes refine how results are ordered.  They are independent and can
be combined.

### All along

| State | Search API parameter | Effect |
|-------|---------------------|--------|
| ☐ off | *(none)* | Default relevance ranking |
| ☑ on  | `ranking=excursionDistance` | Server pre-sorts results by excursion distance from the corridor |

When **all along** is on the Search API itself ranks results by how far out
of the way they are, cheaply and without extra network calls. The searched
stretch is the whole remaining route, or only the **within min** window when
that field is set.

#### Spreading results across the whole remaining route

A single `ranking=excursionDistance` call can still bunch every result near
one end of a long trip, since real-world place density is rarely uniform
along a route. Whenever the **remaining** route — from your current position
to the destination, not the full start-to-stop route — is long enough
relative to the number of requested results (more than 1&nbsp;km of
remaining route per result), the app instead splits that remaining route
into equal-length slices, searches each slice's corridor in
parallel, and merges the results: one pick per slice first, then any slice
that came back empty has its slot redistributed to whichever other slice has
the next-best backup candidate.

There is at most one slice per requested result and at most 20 slices, and
each slice is at least 20&nbsp;km long, so a stretch shorter than 40&nbsp;km
is searched in one call. A 60-minute motorway **within min** window of about
90&nbsp;km gets 4 slices.

![Route-stratified POI selection with an empty slice](../sliced_route.jpg)

In the example above, slice 5 returned no restaurants. Its slot is handed to
a slice that returned more than one candidate, so the final 10 results still
spread across the whole Berlin → Hamburg corridor instead of clustering near
one end.

For short remaining routes, or when there is no route at all, this is a
no-op: exactly one corridor search is made, same as before. For the exact
threshold and the redistribution algorithm, see the
[Route math appendix](../reference/route_math.md) or its
[code counterpart](../reference/route_code.md).

### Travel time

| State | Client post-processing | Sort key |
|-------|------------------------|----------|
| ☐ off | *(none)* | Order returned by the Search API |
| ☑ on  | Calls Routing API once per result | See table below |

When **travel time** is on the app calls the HERE Routing API for each result
using a single route with a via waypoint: `at → via(result) → stop`. This
efficiently computes both legs (`at → result` and `result → stop`) in one call.
An additional baseline route `at → stop` is computed to calculate excursion
distances. All routing calls are made in parallel using `asyncio.gather`.

Results are then reranked client-side by travel time and optionally filtered
by maximum excursion distance.

The sort key depends on **all along**:

| all along | Sort key |
|-----------|----------|
| ☐ off | `dur_to` — minimise time to *reach* the result from your current position |
| ☑ on  | `dur_to + dur_from` — minimise total round-trip time back to your destination |

For the reranking rules, see the
[Route math appendix](../reference/route_math.md) or its
[code counterpart](../reference/route_code.md).

#### Implementation details

The routing API call for each result includes the street address as a `nameHint`
parameter when available (e.g., `via=52.47,13.37;nameHint=Main Street`), which
helps the routing engine disambiguate locations near complex intersections.

---

## Result button titles

When **travel time** is active each result button title is annotated:

```
<place name> (<dur_to>min, <dur_from>min, <sign><detour_km>km)
```

| Field | Meaning |
|-------|---------|
| `<dur_to>min` | Driving time in minutes from your `at` position to the result |
| `<dur_from>min` | Driving time in minutes from the result to the route destination |
| `<sign><detour_km>km` | Extra kilometres added to (or saved from) the `at → stop` direct route |

The detour sign is computed relative to the **direct** `at → stop` distance, not
the full route from its origin:

* **`+N km`** — the detour adds N km to your remaining journey
* **`-N km`** — the route through this result is shorter than the direct path;
  the routing engine found an optimized path `at → result → stop`

### Example

```
Burger King (3min, 12min, +2km)
```

Means: 3 minutes to drive there, 12 minutes onward to your destination, and
the stop adds 2 km to the remaining journey.

```
Shell (1min, 8min, -1km)
```

Means: the fuel station is practically on your direct path — stopping there
actually saves 1 km compared to the straight `at → stop` route.

---

## Combining ranking modes

| all along | travel time | Behaviour |
|-----------|-------------|-----------|
| ☐ | ☐ | Default relevance — fastest, no extra API calls |
| ☑ | ☐ | Server excursion ranking — one search call, results pre-sorted by corridor proximity |
| ☐ | ☑ | Client travel-time ranking by `dur_to` — one Routing API call per result, sorted by time to reach |
| ☑ | ☑ | Server pre-sort + client reranking by `dur_to + dur_from` — best quality, optimal routing efficiency |

---

For map-rendering details (label collision + fit-bounds zoom), see the
[Map math appendix](../reference/map_math.md) or its
[code counterpart](../reference/map_code.md).
