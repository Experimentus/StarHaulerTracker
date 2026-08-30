"""Static reference data read from the project root (starSystems.json,
cargoTypes.json, ships.json), reloaded automatically whenever the files
change on disk.

- starSystems.json: named Star Citizen locations, hand-curated by the player
  system by system (Pyro first) -- {system: {bodies: {...}, locations:
  [{"name":, "type":, "body": optional}, ...]}}. Replaced the old
  auto-synced options.json: that StarCitizenWiki API dump covered every
  location in the game (most never relevant to hauling) and had no
  system/body structure to group a route by. A system not yet added here
  (e.g. Stanton, until curated) simply contributes no locations -- never a
  guessed one.
- cargoTypes.json: commodity id/name pairs from the same API, used to
  resolve the free-text cargo name Game.log gives us to a stable id for
  future export to other tools. Never guessed -- only an exact
  (case-insensitive) name match is recorded.
- ships.json: ship name/cargo capacity/price/manufacturer (player-supplied),
  used by the top-bar cargo capacity indicator and the Ships affordability page.
- shipCargoGrids.json: per-ship physical cargo hold layout (player-supplied,
  manually measured/verified against ships.json's cargoCapacity) -- one or
  more rectangular zones per ship, each a length x width floor area (letter
  ranges) plus a maximum stack height in SCU-sized grid units.
- containerFootprints.json: real standard SCU container dimensions in grid
  units (length x width x height), sourced from the Star Citizen Wiki. Used
  to compute how much floor space and stack height a given box actually
  occupies on the Cargo Layout page.
- starDistances.json: real point-to-point distances (Gm, player-measured),
  hand-curated incrementally per system as an undirected edge list --
  {system: {unit, edges: [{from, to, distance}, ...]}}. Not expected to be
  a complete matrix between every location pair; a pair with no recorded
  edge simply has no known distance, never an estimated/guessed one.
"""

import json
import os

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STAR_SYSTEMS_PATH = os.path.join(_ROOT_DIR, "starSystems.json")
CARGO_TYPES_PATH = os.path.join(_ROOT_DIR, "cargoTypes.json")
_SHIPS_PATH = os.path.join(_ROOT_DIR, "ships.json")
_SHIP_CARGO_GRIDS_PATH = os.path.join(_ROOT_DIR, "shipCargoGrids.json")
_CONTAINER_FOOTPRINTS_PATH = os.path.join(_ROOT_DIR, "containerFootprints.json")
_STAR_DISTANCES_PATH = os.path.join(_ROOT_DIR, "starDistances.json")

_caches = {}


def _load_json_cached(path, cache_key, build):
    """Return build(entries) for the JSON array at path, re-reading only when
    the file's mtime changes. Returns the previous good value (or the
    fallback) if the file is missing or invalid, so a bad edit never crashes
    the app -- it just keeps the last known-good reference data."""
    cache = _caches.setdefault(cache_key, {"mtime": None, "value": build([])})
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return cache["value"]

    if cache["mtime"] != mtime:
        try:
            with open(path, "r", encoding="utf-8") as f:
                entries = json.load(f)
        except (OSError, json.JSONDecodeError):
            return cache["value"]
        cache["value"] = build(entries)
        cache["mtime"] = mtime

    return cache["value"]


def get_star_systems():
    """{"Pyro": {"bodies": {...}, "locations": [{"name":, "type":, "body": optional}, ...]}, ...}
    -- see module docstring. Missing/invalid file falls back to {}, same
    never-crash-on-a-bad-edit contract as every other reference file here."""
    return _load_json_cached(_STAR_SYSTEMS_PATH, "star_systems", lambda data: data if isinstance(data, dict) else {})


def get_reference_location_names():
    names = set()
    for system in get_star_systems().values():
        for loc in system.get("locations", []):
            if loc.get("name"):
                names.add(loc["name"])
    return sorted(names)


def get_reference_cargo_names():
    return _load_json_cached(
        CARGO_TYPES_PATH, "cargo_names", lambda entries: sorted({e["name"] for e in entries if e.get("name")})
    )


def get_cargo_type_id_map():
    """{lowercased commodity name: id}."""
    return _load_json_cached(
        CARGO_TYPES_PATH,
        "cargo_types",
        lambda entries: {e["name"].lower(): e["id"] for e in entries if e.get("name") and e.get("id") is not None},
    )


def resolve_cargo_type_id(name):
    if not name:
        return None
    return get_cargo_type_id_map().get(name.strip().lower())


def get_ships():
    """[{"name":..., "cargoCapacity":..., "price":..., "manufacturer":...}, ...]
    sorted by name. Every entry from ships.json is included (fighters and
    ground vehicles too, cargoCapacity 0) -- callers that only care about
    haulers (e.g. the top-bar capacity picker) filter client-side. "price" is
    the cheapest in-game aUEC price seen across sale locations, or null for
    ships not currently purchasable in-game (pledge/concept only)."""
    return _load_json_cached(
        _SHIPS_PATH,
        "ships",
        lambda entries: sorted(
            (
                {
                    "id": e.get("id"),
                    "name": e["name"],
                    "cargoCapacity": e.get("cargoCapacity") or 0,
                    "price": e.get("price"),
                    "manufacturer": e.get("manufacturer"),
                }
                for e in entries
                if e.get("name")
            ),
            key=lambda s: s["name"],
        ),
    )


def get_ship_cargo_grids():
    """{ship_id: [zones]} for every ship with a manually-defined cargo hold
    layout. A ship not present here simply has no Cargo Layout support yet
    -- never a fabricated/guessed grid."""
    return _load_json_cached(
        _SHIP_CARGO_GRIDS_PATH,
        "ship_cargo_grids",
        lambda entries: {e["ship_id"]: e["zones"] for e in entries if e.get("ship_id") is not None},
    )


def get_ship_cargo_grid(ship_id):
    return get_ship_cargo_grids().get(ship_id)


def get_ships_with_cargo_grids():
    """The subset of get_ships() that also have a shipCargoGrids.json entry
    -- drives the Cargo Layout page's ship picker, since only these can
    actually be rendered."""
    grid_ids = get_ship_cargo_grids().keys()
    return [s for s in get_ships() if s["id"] in grid_ids]


def get_container_footprints():
    """[{"scu":, "length":, "width":, "height":}, ...] -- real standard SCU
    container dimensions in grid units, sourced from the Star Citizen Wiki."""
    return _load_json_cached(
        _CONTAINER_FOOTPRINTS_PATH,
        "container_footprints",
        lambda entries: sorted(
            (e for e in entries if e.get("scu") and e.get("length") and e.get("width") and e.get("height")),
            key=lambda e: e["scu"],
        ),
    )


def resolve_container_footprint(box_scu):
    """The real footprint of the smallest standard container that can hold
    box_scu -- falls back to the largest standard size when box_scu exceeds
    every known size, and to the next-larger size when box_scu doesn't
    exactly match one (e.g. a remainder box from splitting a delivery's
    total_scu by the mission's chosen container_size). Never returns a
    footprint smaller than what's actually needed to hold the SCU given."""
    footprints = get_container_footprints()
    if not footprints:
        return None
    for f in footprints:
        if f["scu"] >= box_scu:
            return f
    return footprints[-1]


def get_star_distances():
    """{system: {"unit":, "edges": [{"from":, "to":, "distance":}, ...]}, ...}
    -- see module docstring. Missing/invalid file falls back to {}."""
    return _load_json_cached(_STAR_DISTANCES_PATH, "star_distances", lambda data: data if isinstance(data, dict) else {})


def _location_body(system, name):
    """The planet/moon a named location belongs to, per starSystems.json's
    'body' field on that location -- None if the location isn't listed
    there, or has no body recorded (e.g. a station not tied to one specific
    body, or a body itself)."""
    for loc in get_star_systems().get(system, {}).get("locations", []):
        if loc.get("name") == name:
            return loc.get("body")
    return None


def _equivalence_class(system, name):
    """Every name known to be at the same physical position as `name`,
    transitively, via zero-distance edges (e.g. Ruin Station and Terminus,
    or Orbituary and Bloom -- a station confirmed by the player to be
    effectively co-located with the body it orbits). Always includes
    `name` itself, even if it appears nowhere in the data."""
    edges = get_star_distances().get(system, {}).get("edges", [])
    group = {name}
    changed = True
    while changed:
        changed = False
        for edge in edges:
            if edge.get("distance") != 0:
                continue
            a, b = edge.get("from"), edge.get("to")
            if a in group and b not in group:
                group.add(b)
                changed = True
            elif b in group and a not in group:
                group.add(a)
                changed = True
    return group


def resolve_distance(system, location_a, location_b):
    """The distance between two locations in the given system.

    1. Equivalence-aware exact lookup: if either location is known (via a
       zero-distance edge) to be co-located with something else -- e.g.
       Bloom with Orbituary -- any real measured edge from that other name
       counts too, so Bloom<->X resolves via Orbituary<->X once we know
       they're the same point. This is a straight substitution, not
       shortest-path routing through the graph -- hopping through an
       unrelated real (non-zero) edge would understate the true distance.
    2. One-hop fallback via a location's own parent body (starSystems.json's
       'body' field), for a location -- typically an outpost -- with no
       direct/equivalence-aware measurement of its own. Some contracts
       deliver to an outpost on a planet, not just station to station, and
       those otherwise have no distance data at all. Imprecise within a
       body's own neighborhood, but the right order of magnitude for route
       planning between systems/stations.

    Returns None only when neither is available -- never fabricates a
    number with nothing real behind it."""
    if location_a == location_b:
        return 0

    edges = get_star_distances().get(system, {}).get("edges", [])

    def direct(a, b):
        for edge in edges:
            if (edge.get("from") == a and edge.get("to") == b) or (
                edge.get("from") == b and edge.get("to") == a
            ):
                return edge.get("distance")
        return None

    class_a = _equivalence_class(system, location_a)
    class_b = _equivalence_class(system, location_b)
    if class_a & class_b:
        return 0
    for a in class_a:
        for b in class_b:
            result = direct(a, b)
            if result is not None:
                return result

    body_a = _location_body(system, location_a)
    body_b = _location_body(system, location_b)

    if body_a and body_a not in class_a:
        result = resolve_distance(system, body_a, location_b)
        if result is not None:
            return result
    if body_b and body_b not in class_b:
        result = resolve_distance(system, location_a, body_b)
        if result is not None:
            return result
    if body_a and body_b and body_a != body_b:
        result = resolve_distance(system, body_a, body_b)
        if result is not None:
            return result

    return None
