"""Static reference data read from the project root (options.json,
cargoTypes.json, ships.json), reloaded automatically whenever the files
change on disk.

- options.json: named Star Citizen locations (name/system/type), sourced
  from the StarCitizenWiki API (github.com/StarCitizenWiki/API, MIT-licensed
  code; game data community-sourced from game files under CIG's fan content
  policy). Kept refreshed by scwiki_sync.py. Only names are surfaced for the
  pickup-location picker.
- cargoTypes.json: commodity id/name pairs from the same API, used to
  resolve the free-text cargo name Game.log gives us to a stable id for
  future export to other tools. Never guessed -- only an exact
  (case-insensitive) name match is recorded.
- ships.json: ship name/cargo capacity/price/manufacturer (player-supplied),
  used by the top-bar cargo capacity indicator and the Ships affordability page.
"""

import json
import os

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCATIONS_PATH = os.path.join(_ROOT_DIR, "options.json")
CARGO_TYPES_PATH = os.path.join(_ROOT_DIR, "cargoTypes.json")
_SHIPS_PATH = os.path.join(_ROOT_DIR, "ships.json")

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


def get_reference_location_names():
    return _load_json_cached(
        LOCATIONS_PATH, "locations", lambda entries: sorted({e["name"] for e in entries if e.get("name")})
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
