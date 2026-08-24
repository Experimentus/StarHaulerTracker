"""Seeds and refreshes options.json/cargoTypes.json from the StarCitizenWiki
API (https://github.com/StarCitizenWiki/API -- MIT-licensed code; game data
community-sourced from game files, same basis every other Star Citizen
community tool relies on).

The app must keep working fully offline, so this only ever runs as a
background refresh: sync_if_stale() is called once at startup, checks a
timestamp saved in config.json, and does nothing unless more than a day has
passed. The actual fetch happens on a daemon thread so a slow or unreachable
API never delays startup. On any failure, the existing local
options.json/cargoTypes.json snapshot is left untouched -- there is always
already-good data on disk from the moment the app is first cloned/run.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request

import config
import reference_data

API_BASE = "https://api.star-citizen.wiki/api"
USER_AGENT = "StarHaulerTracker/1.0 (github.com/StarCitizenWiki/API data)"
SYNC_INTERVAL_SECONDS = 24 * 60 * 60
PAGE_SIZE = 200
REQUEST_TIMEOUT_SECONDS = 15


def sync_if_stale():
    """Call once at app startup. Non-blocking."""
    cfg = config.load_config()
    last_synced = cfg.get("reference_data_synced_at")
    try:
        stale = last_synced is None or (time.time() - float(last_synced)) >= SYNC_INTERVAL_SECONDS
    except (TypeError, ValueError):
        stale = True
    if not stale:
        return
    threading.Thread(target=_sync_now, daemon=True).start()


def _sync_now():
    try:
        location_count = _sync_locations()
        commodity_count = _sync_commodities()
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError) as exc:
        print(f"[scwiki_sync] Reference data refresh failed, keeping existing local data: {exc}")
        return

    cfg = config.load_config()
    cfg["reference_data_synced_at"] = time.time()
    config.save_config(cfg)
    print(f"[scwiki_sync] Synced {location_count} locations and {commodity_count} commodities from star-citizen.wiki")


def _fetch_all_pages(endpoint):
    items = []
    page = 1
    while True:
        url = f"{API_BASE}/{endpoint}?page[size]={PAGE_SIZE}&page[number]={page}"
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
        items.extend(payload.get("data", []))
        meta = payload.get("meta", {})
        if page >= meta.get("last_page", page):
            break
        page += 1
    return items


def _write_json_atomic(path, data):
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)


def _sync_locations():
    raw = _fetch_all_pages("locations")
    normalized = [
        {
            "name": item["name"],
            "system": item.get("system"),
            "type": (item.get("type") or {}).get("name"),
        }
        for item in raw
        if item.get("name")
    ]
    _write_json_atomic(reference_data.LOCATIONS_PATH, normalized)
    return len(normalized)


def _sync_commodities():
    raw = _fetch_all_pages("commodities")
    normalized = [
        {"id": item["uuid"], "name": item["name"]} for item in raw if item.get("name") and item.get("uuid")
    ]
    _write_json_atomic(reference_data.CARGO_TYPES_PATH, normalized)
    return len(normalized)


if __name__ == "__main__":
    # Manual one-off seed/refresh: `python scwiki_sync.py`
    _sync_now()
