"""Persistent settings (Game.log path, port, browser/watch behavior)."""

import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
DB_PATH = os.path.join(DATA_DIR, "starhaulertracker.db")

_COMMON_LOG_SUBPATHS = (
    r"Program Files\Roberts Space Industries\StarCitizen\LIVE\Game.log",
    r"Program Files (x86)\Roberts Space Industries\StarCitizen\LIVE\Game.log",
    r"Roberts Space Industries\StarCitizen\LIVE\Game.log",
)

# Directories not worth recursing into during the fallback scan -- large,
# irrelevant system trees that would otherwise waste most of the search time.
_SCAN_SKIP_DIRS = {
    "windows", "$recycle.bin", "system volume information", "programdata",
    "$windows.~bt", "$windows.~ws", "recovery", "perflogs",
}
_SCAN_MAX_DEPTH = 4


def detect_star_citizen_log_path():
    """Best-effort scan of common Star Citizen install locations across every
    drive letter. The RSI Launcher lets players install to any drive *and*
    rename/relocate its own install folder (e.g. "D:\\Game\\RSI\\..." instead
    of the default "Program Files\\Roberts Space Industries\\..."), so a
    fixed path list alone isn't reliable. Checks the common defaults first
    (instant), then falls back to a depth-limited scan for any
    "...\\StarCitizen\\LIVE\\Game.log" folder, since that inner structure is
    part of the game install itself and not something players customize.
    Returns the first Game.log found, or None."""
    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        for subpath in _COMMON_LOG_SUBPATHS:
            candidate = f"{drive}:\\{subpath}"
            if os.path.exists(candidate):
                return candidate

    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = f"{drive}:\\"
        if os.path.isdir(root):
            found = _find_star_citizen_folder(root, _SCAN_MAX_DEPTH)
            if found:
                return os.path.join(found, "LIVE", "Game.log")
    return None


def _find_star_citizen_folder(directory, depth_remaining):
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return None

    for entry in entries:
        if entry.name.lower() in _SCAN_SKIP_DIRS:
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if entry.name == "StarCitizen" and os.path.exists(os.path.join(entry.path, "LIVE", "Game.log")):
            return entry.path

    if depth_remaining <= 0:
        return None
    for entry in entries:
        if entry.name.lower() in _SCAN_SKIP_DIRS:
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        found = _find_star_citizen_folder(entry.path, depth_remaining - 1)
        if found:
            return found
    return None


def default_config():
    return {
        "log_path": detect_star_citizen_log_path() or "",
        "port": 8080,
        "auto_open_browser": True,
        "start_watching_on_launch": True,
        "reference_data_synced_at": None,
        "bank_balance": None,
    }


def load_config():
    cfg = default_config()
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    else:
        save_config(cfg)
    return cfg


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
