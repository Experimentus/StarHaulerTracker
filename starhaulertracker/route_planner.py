"""Route planning for the Delivery Route dashboard tab: given a start and end
location, find the shortest order in which to visit every location a
currently active contract still needs a stop at.

Consumes database.get_active_travel_locations() (the "where do I still need
to go" data) and reference_data.resolve_distance() (real, measured
distances -- see that module's docstring for what "resolvable" means).
Never invents an order for a stop with no resolvable distance to anything
else in the route -- it's reported separately as unreachable instead."""

import itertools

import database
import reference_data


def get_travel_points(system):
    """Every named point in `system` usable as a route start/end -- both
    bodies (planets/moons) and locations (stations/outposts/etc.) from
    starSystems.json. A system not yet curated there simply has none."""
    data = reference_data.get_star_systems().get(system, {})
    names = set(data.get("bodies", {}).keys())
    names.update(loc["name"] for loc in data.get("locations", []) if loc.get("name"))
    return sorted(names)


def _held_karp(start, end, stops, dist):
    """Exact shortest path visiting every stop exactly once, from start to
    end. If end is None, the path may finish at whichever stop is cheapest
    overall -- there's no fixed destination to return to or close out at.
    dist[(a, b)] must hold a real number for every pair used below --
    callers must filter out unreachable stops first."""
    n = len(stops)
    if n == 0:
        return [], (0 if end is None else dist[(start, end)])

    full = (1 << n) - 1
    # best[mask][i] = shortest distance from start, having visited exactly
    # the stops in `mask`, currently sitting at stops[i].
    best = [[None] * n for _ in range(1 << n)]
    parent = [[None] * n for _ in range(1 << n)]

    for i in range(n):
        mask = 1 << i
        best[mask][i] = dist[(start, stops[i])]

    for mask in range(1 << n):
        for i in range(n):
            if best[mask][i] is None:
                continue
            if not (mask & (1 << i)):
                continue
            cost_here = best[mask][i]
            for j in range(n):
                if mask & (1 << j):
                    continue
                next_mask = mask | (1 << j)
                candidate = cost_here + dist[(stops[i], stops[j])]
                if best[next_mask][j] is None or candidate < best[next_mask][j]:
                    best[next_mask][j] = candidate
                    parent[next_mask][j] = i

    best_last, best_cost = None, None
    for i in range(n):
        if best[full][i] is None:
            continue
        total = best[full][i] if end is None else best[full][i] + dist[(stops[i], end)]
        if best_cost is None or total < best_cost:
            best_cost, best_last = total, i

    order = []
    mask, i = full, best_last
    while i is not None:
        order.append(stops[i])
        prev_i = parent[mask][i]
        mask ^= 1 << i
        i = prev_i
    order.reverse()
    return order, best_cost


def _nearest_neighbor(start, end, stops, dist):
    """Heuristic fallback for stop counts too large for exact Held-Karp DP.
    Not guaranteed optimal -- callers must surface that to the user. If end
    is None, the path simply ends at the last stop reached."""
    remaining = list(stops)
    order = []
    current = start
    total = 0
    while remaining:
        nxt = min(remaining, key=lambda s: dist[(current, s)])
        total += dist[(current, nxt)]
        order.append(nxt)
        remaining.remove(nxt)
        current = nxt
    if end is not None:
        total += dist[(current, end)]
    return order, total


_HELD_KARP_LIMIT = 13


def compute_route(system, start, end=None):
    """The shortest route from start that visits every location a currently
    active contract needs a stop at. If end is given, the route must finish
    there; if end is None (or blank), the route ends wherever turns out
    fastest -- forcing a specific return point when any ordering would do
    can only ever make the trip longer or equal, never shorter.

    Returns {"order": [start, ...], "legs": [{"from", "to", "distance"}],
    "total_distance", "unit", "stops": {location: [stop, ...]},
    "unreachable": [location, ...], "exact": bool}. Each stop dict carries an
    "objective_type" of "pickup" or "delivery" -- callers use this to keep a
    delivery from ever being attributed to the start of the path: it hasn't
    been reached yet at departure, only on a later visit (e.g. the return
    leg of a round trip where start and end are the same place).

    A required stop with no resolvable distance to every other point in the
    route is left out of the order entirely and reported in "unreachable" --
    never guessed into a position. "exact" is False only when the fallback
    nearest-neighbor heuristic had to be used because there were too many
    stops for the exact Held-Karp solver."""
    end = end or None
    travel = database.get_active_travel_locations()
    stops_by_location = {}
    for objective_type, buckets in (("pickup", travel["pickups"]), ("delivery", travel["deliveries"])):
        for bucket in buckets:
            tagged = [{**stop, "objective_type": objective_type} for stop in bucket["stops"]]
            stops_by_location.setdefault(bucket["location"], []).extend(tagged)

    # A delivery destined for the start itself can't be completed at
    # departure -- it's only reachable by coming back. With no end chosen,
    # that means the trip is a round trip whether or not the free-endpoint
    # search would otherwise have picked somewhere else to finish.
    if not end and any(s["objective_type"] == "delivery" for s in stops_by_location.get(start, [])):
        end = start

    excluded = {start} | ({end} if end else set())
    required = sorted(loc for loc in stops_by_location if loc not in excluded)

    nodes = [start] + required + ([end] if end else [])
    dist = {}
    for a, b in itertools.combinations(set(nodes), 2):
        d = reference_data.resolve_distance(system, a, b)
        if d is not None:
            dist[(a, b)] = d
            dist[(b, a)] = d
    if end and start == end:
        dist[(start, end)] = 0

    unit = reference_data.get_star_distances().get(system, {}).get("unit", "Gm")

    def no_route_result(unreachable):
        return {
            "order": [],
            "legs": [],
            "total_distance": None,
            "unit": unit,
            "stops": stops_by_location,
            "unreachable": sorted(set(unreachable)),
            "exact": True,
        }

    unreachable = []
    usable = []
    for loc in required:
        if any((loc, other) in dist for other in nodes if other != loc):
            usable.append(loc)
        else:
            unreachable.append(loc)

    if not usable:
        if not end:
            return {
                "order": [start],
                "legs": [],
                "total_distance": 0,
                "unit": unit,
                "stops": stops_by_location,
                "unreachable": sorted(set(unreachable)),
                "exact": True,
            }
        distance = dist.get((start, end))
        if distance is None:
            return no_route_result(unreachable)
        return {
            "order": [start, end] if start != end else [start],
            "legs": [] if start == end else [{"from": start, "to": end, "distance": distance}],
            "total_distance": distance,
            "unit": unit,
            "stops": stops_by_location,
            "unreachable": sorted(set(unreachable)),
            "exact": True,
        }

    # Any usable stop still missing a distance to some other node in this
    # exact set can't be placed by the solver either -- drop it too.
    while True:
        neighbors = [start] + ([end] if end else []) + usable
        still_unreachable = [
            loc for loc in usable if any((loc, other) not in dist for other in neighbors if other != loc)
        ]
        if not still_unreachable:
            break
        for loc in still_unreachable:
            usable.remove(loc)
            unreachable.append(loc)
        if not usable:
            break

    unreachable = sorted(set(unreachable))

    if usable:
        exact = len(usable) <= _HELD_KARP_LIMIT
        solver = _held_karp if exact else _nearest_neighbor
        order, total = solver(start, end, usable, dist)
    elif end:
        order, total, exact = [], dist.get((start, end)), True
        if total is None:
            return no_route_result(unreachable)
    else:
        order, total, exact = [], 0, True

    full_order = [start] + order + ([end] if end else [])
    legs = []
    for a, b in zip(full_order, full_order[1:]):
        legs.append({"from": a, "to": b, "distance": dist[(a, b)]})

    return {
        "order": full_order,
        "legs": legs,
        "total_distance": total,
        "unit": unit,
        "stops": stops_by_location,
        "unreachable": unreachable,
        "exact": exact,
    }
