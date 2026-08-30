"""SQLite persistence for missions and objectives.

A single connection guarded by a re-entrant lock is used throughout -- this is
a local single-user app with low write volume, so this is simpler and safer
than per-thread connections while still being safe to call from both the
Flask request threads and the background log watcher thread.
"""

import os
import sqlite3
import threading
from datetime import datetime, timezone

from models import (
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUS_ABANDONED,
    STATUS_FAILED,
    OBJECTIVE_TYPE_PICKUP,
    OBJECTIVE_TYPE_DROPOFF,
    classify_objective_type,
)
from parser import clean_location_name
from reference_data import (
    resolve_cargo_type_id,
    get_ship_cargo_grid,
    resolve_container_footprint,
    get_container_footprints,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS missions (
    mission_id TEXT PRIMARY KEY,
    display_title TEXT,
    rank TEXT,
    shipment_size TEXT,
    source_summary TEXT,
    destination_summary TEXT,
    cargo TEXT,
    total_scu INTEGER DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'Active',
    accepted_at TEXT,
    completed_at TEXT,
    reward INTEGER,
    generator TEXT,
    internal_contract TEXT,
    contract_definition_id TEXT,
    first_seen_session TEXT,
    last_seen_at TEXT,
    dismissed INTEGER NOT NULL DEFAULT 0,
    container_size INTEGER,
    reward_banked_amount INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS objectives (
    mission_id TEXT NOT NULL,
    objective_id TEXT NOT NULL,
    objective_type TEXT,
    cargo TEXT,
    cargo_type_id INTEGER,
    destination TEXT,
    current_scu INTEGER,
    total_scu INTEGER,
    status TEXT NOT NULL DEFAULT 'Active',
    completed_at TEXT,
    position_x REAL,
    position_y REAL,
    position_z REAL,
    zone_host_id TEXT,
    skipped INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (mission_id, objective_id)
);

CREATE TABLE IF NOT EXISTS cargo_placements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ship_id INTEGER NOT NULL,
    mission_id TEXT NOT NULL,
    objective_id TEXT NOT NULL,
    box_index INTEGER NOT NULL,
    box_scu INTEGER NOT NULL,
    zone_name TEXT NOT NULL,
    length_pos TEXT NOT NULL,
    width_pos TEXT NOT NULL,
    height_pos INTEGER NOT NULL DEFAULT 0,
    UNIQUE(mission_id, objective_id, box_index)
);

CREATE INDEX IF NOT EXISTS idx_objectives_mission ON objectives(mission_id);
CREATE INDEX IF NOT EXISTS idx_missions_status ON missions(status);
CREATE INDEX IF NOT EXISTS idx_cargo_placements_ship ON cargo_placements(ship_id);
"""

_lock = threading.RLock()
_conn = None


def init_db(db_path):
    global _conn
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    _conn = sqlite3.connect(db_path, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    with _lock:
        _conn.execute("PRAGMA foreign_keys = ON")
        _conn.executescript(_SCHEMA_SQL)
        _migrate_schema()
        _backfill_clean_location_names()
        _conn.commit()


def _migrate_schema():
    """CREATE TABLE IF NOT EXISTS is a no-op on a table that already exists,
    so a database file created before a column was added needs it patched in
    explicitly (e.g. the 'dismissed' column added for manual mission cleanup)."""
    mission_columns = {row["name"] for row in _conn.execute("PRAGMA table_info(missions)").fetchall()}
    if "dismissed" not in mission_columns:
        _conn.execute("ALTER TABLE missions ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0")
    if "container_size" not in mission_columns:
        _conn.execute("ALTER TABLE missions ADD COLUMN container_size INTEGER")
    if "reward_banked_amount" not in mission_columns:
        _conn.execute("ALTER TABLE missions ADD COLUMN reward_banked_amount INTEGER NOT NULL DEFAULT 0")

    objective_columns = {row["name"] for row in _conn.execute("PRAGMA table_info(objectives)").fetchall()}
    for column in ("position_x", "position_y", "position_z"):
        if column not in objective_columns:
            _conn.execute(f"ALTER TABLE objectives ADD COLUMN {column} REAL")
    if "zone_host_id" not in objective_columns:
        _conn.execute("ALTER TABLE objectives ADD COLUMN zone_host_id TEXT")
    if "cargo_type_id" not in objective_columns:
        _conn.execute("ALTER TABLE objectives ADD COLUMN cargo_type_id INTEGER")
    if "skipped" not in objective_columns:
        _conn.execute("ALTER TABLE objectives ADD COLUMN skipped INTEGER NOT NULL DEFAULT 0")


def _backfill_clean_location_names():
    """One-time cleanup for destinations/summaries recorded before
    clean_location_name() started stripping the game's own "above <Body>" /
    "at the L<n> Lagrange of <Body>" positional text from a destination --
    e.g. "Ruin Station above Pyro VI" becomes "Ruin Station", matching
    starSystems.json so the route planner can actually route to it. A no-op
    once everything is already clean, so safe to run on every startup."""
    for row in _conn.execute(
        "SELECT mission_id, objective_id, destination FROM objectives "
        "WHERE destination IS NOT NULL AND destination != ''"
    ).fetchall():
        cleaned = clean_location_name(row["destination"])
        if cleaned != row["destination"]:
            _conn.execute(
                "UPDATE objectives SET destination = ? WHERE mission_id = ? AND objective_id = ?",
                (cleaned, row["mission_id"], row["objective_id"]),
            )

    for row in _conn.execute(
        "SELECT mission_id, source_summary, destination_summary FROM missions "
        "WHERE source_summary IS NOT NULL OR destination_summary IS NOT NULL"
    ).fetchall():
        new_source = _clean_route_segment(row["source_summary"])
        new_destination = _clean_route_segment(row["destination_summary"])
        if new_source != row["source_summary"] or new_destination != row["destination_summary"]:
            _conn.execute(
                "UPDATE missions SET source_summary = ?, destination_summary = ? WHERE mission_id = ?",
                (new_source, new_destination, row["mission_id"]),
            )


def close_db():
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _clean_route_segment(segment):
    """A route segment can name several stops (comma-separated) -- each one
    is cleaned individually via clean_location_name (stripping the game's
    "above <Body>"/"at the L<n> Lagrange of <Body>" positional text), then
    rejoined, so cleaning multiple names never collapses them into one."""
    if not segment:
        return None
    names = [clean_location_name(part) for part in segment.split(",")]
    names = [name for name in names if name]
    return ", ".join(names) or None


def _split_route(route_summary):
    if not route_summary:
        return None, None
    if "->" in route_summary:
        source, _, destination = route_summary.partition("->")
        return _clean_route_segment(source), _clean_route_segment(destination)
    return _clean_route_segment(route_summary), None


def _ensure_mission_row(mission_id, ts):
    """Defensively create a bare mission row if an objective/completion event
    arrives before Contract Accepted was ever seen (e.g. app started mid-mission)."""
    _conn.execute(
        """INSERT INTO missions (mission_id, display_title, status, accepted_at, last_seen_at, cargo, total_scu)
           VALUES (?, '', ?, ?, ?, '', 0)
           ON CONFLICT(mission_id) DO NOTHING""",
        (mission_id, STATUS_ACTIVE, ts, ts),
    )


def upsert_mission_accepted(mission_id, title, rank, shipment_size, route_summary, timestamp=None):
    """Insert a newly accepted mission, or -- if the Mission ID already exists
    (restored/replayed contract after a crash or restart) -- just bump last_seen_at.

    A mission row can also already exist with a blank display_title: in the
    real Game.log, CLocalMissionPhaseMarker::CreateMarker for a mission's
    objectives can appear *before* its Contract Accepted notification line,
    and record_objective_marker()/complete_objective() defensively create a
    bare placeholder row so they have something to attach to. That is not a
    real restore -- the title/rank/shipment_size/route were never actually
    recorded yet, so they must be filled in now instead of being skipped.

    Returns True if this populated a mission's real details for the first
    time (new row or filling in a blank placeholder), False if it was a true
    restore of an already fully-known mission.
    """
    ts = timestamp or _now_iso()
    source, destination = _split_route(route_summary)
    with _lock:
        row = _conn.execute("SELECT display_title FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        if row is None:
            _conn.execute(
                """INSERT INTO missions
                   (mission_id, display_title, rank, shipment_size, source_summary,
                    destination_summary, cargo, total_scu, status, accepted_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, '', 0, ?, ?, ?)""",
                (mission_id, title, rank, shipment_size, source, destination, STATUS_ACTIVE, ts, ts),
            )
            _conn.commit()
            return True
        if not row["display_title"]:
            _conn.execute(
                """UPDATE missions SET display_title = ?, rank = ?, shipment_size = ?,
                   source_summary = ?, destination_summary = ?, last_seen_at = ?
                   WHERE mission_id = ?""",
                (title, rank, shipment_size, source, destination, ts, mission_id),
            )
            _conn.commit()
            return True
        _conn.execute("UPDATE missions SET last_seen_at = ? WHERE mission_id = ?", (ts, mission_id))
        _conn.commit()
        return False


def upsert_objective(mission_id, objective_id, objective_type, cargo, destination, current_scu, total_scu, timestamp=None):
    ts = timestamp or _now_iso()
    with _lock:
        _ensure_mission_row(mission_id, ts)
        cargo_type_id = resolve_cargo_type_id(cargo)
        _conn.execute(
            """INSERT INTO objectives
                (mission_id, objective_id, objective_type, cargo, cargo_type_id, destination, current_scu, total_scu, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(mission_id, objective_id) DO UPDATE SET
                 objective_type = excluded.objective_type,
                 cargo = excluded.cargo,
                 cargo_type_id = excluded.cargo_type_id,
                 destination = excluded.destination,
                 current_scu = excluded.current_scu,
                 total_scu = excluded.total_scu""",
            (mission_id, objective_id, objective_type, cargo, cargo_type_id, destination, current_scu, total_scu, STATUS_ACTIVE),
        )
        _conn.execute("UPDATE missions SET last_seen_at = ? WHERE mission_id = ?", (ts, mission_id))
        _recompute_mission_cargo_totals(mission_id)
        _conn.commit()


def record_objective_marker(
    mission_id,
    objective_id,
    objective_type,
    generator,
    internal_contract,
    contract_definition_id,
    position_x,
    position_y,
    position_z,
    zone_host_id,
    timestamp=None,
):
    """CLocalMissionPhaseMarker::CreateMarker fires for every objective
    (pickups included) right when a mission is accepted -- unlike delivery
    notification lines, this lets us know a pickup objective exists, and how
    many, before it's ever completed. Only marker-owned columns are touched
    on conflict so this never clobbers progress/status recorded elsewhere."""
    ts = timestamp or _now_iso()
    with _lock:
        _ensure_mission_row(mission_id, ts)
        _conn.execute(
            """INSERT INTO objectives
                (mission_id, objective_id, objective_type, status, position_x, position_y, position_z, zone_host_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(mission_id, objective_id) DO UPDATE SET
                 objective_type = excluded.objective_type,
                 position_x = excluded.position_x,
                 position_y = excluded.position_y,
                 position_z = excluded.position_z,
                 zone_host_id = excluded.zone_host_id""",
            (mission_id, objective_id, objective_type, STATUS_ACTIVE, position_x, position_y, position_z, zone_host_id),
        )
        _conn.execute(
            "UPDATE missions SET generator = ?, internal_contract = ?, contract_definition_id = ?, last_seen_at = ? "
            "WHERE mission_id = ?",
            (generator, internal_contract, contract_definition_id, ts, mission_id),
        )
        _conn.commit()


def complete_objective(mission_id, objective_id, timestamp=None):
    ts = timestamp or _now_iso()
    with _lock:
        _ensure_mission_row(mission_id, ts)
        _conn.execute(
            """INSERT INTO objectives (mission_id, objective_id, objective_type, status, completed_at)
               VALUES (?, ?, ?, 'Completed', ?)
               ON CONFLICT(mission_id, objective_id) DO UPDATE SET
                 status = 'Completed', completed_at = excluded.completed_at""",
            (mission_id, objective_id, classify_objective_type(objective_id), ts),
        )
        _conn.execute("UPDATE missions SET last_seen_at = ? WHERE mission_id = ?", (ts, mission_id))
        # Delivered cargo has left the ship -- a stale Cargo Layout placement
        # for it would keep showing space as used that's actually free now.
        _conn.execute(
            "DELETE FROM cargo_placements WHERE mission_id = ? AND objective_id = ?", (mission_id, objective_id)
        )
        _conn.commit()


def _recompute_mission_cargo_totals(mission_id):
    """Mission total_scu/cargo are derived from Dropoff objective records
    only, never from the contract title (handoff doc section 6/22) --
    summed per distinct objective_id so repeated progress updates never
    double count. Pickup objectives can also carry a manually-entered
    cargo/total_scu (a free-form note for the player, e.g. "Tungsten, 50
    SCU picked up here") -- deliberately excluded here, since a pickup and
    its matching dropoff naturally share the same cargo name and would
    otherwise double the total the moment both are filled in."""
    rows = _conn.execute(
        "SELECT cargo, SUM(total_scu) AS scu FROM objectives "
        "WHERE mission_id = ? AND objective_type = ? AND total_scu IS NOT NULL AND cargo IS NOT NULL AND cargo != '' "
        "GROUP BY cargo",
        (mission_id, OBJECTIVE_TYPE_DROPOFF),
    ).fetchall()
    total = sum(r["scu"] or 0 for r in rows)
    cargo_types = ", ".join(r["cargo"] for r in rows)
    _conn.execute("UPDATE missions SET total_scu = ?, cargo = ? WHERE mission_id = ?", (total, cargo_types, mission_id))


def _set_terminal_status(mission_id, status, ts):
    with _lock:
        row = _conn.execute("SELECT status FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        if row is None:
            _conn.execute(
                """INSERT INTO missions (mission_id, display_title, status, accepted_at, completed_at, last_seen_at, cargo, total_scu)
                   VALUES (?, '', ?, ?, ?, ?, '', 0)""",
                (mission_id, status, ts, ts, ts),
            )
        elif row["status"] == STATUS_ACTIVE:
            _conn.execute(
                "UPDATE missions SET status = ?, completed_at = ?, last_seen_at = ? WHERE mission_id = ?",
                (status, ts, ts, mission_id),
            )
            # Completing goes through complete_objective() per delivery, which
            # already clears its own placements -- but abandoning/failing
            # skips that entirely, so any cargo already placed for this
            # mission would otherwise stay stuck in the grid forever.
            _conn.execute("DELETE FROM cargo_placements WHERE mission_id = ?", (mission_id,))
        else:
            # Already in a terminal state -- treat this as confirmation only
            # (handoff doc section 9) rather than overwriting it.
            _conn.execute("UPDATE missions SET last_seen_at = ? WHERE mission_id = ?", (ts, mission_id))
        _conn.commit()


def complete_mission(mission_id, timestamp=None):
    _set_terminal_status(mission_id, STATUS_COMPLETED, timestamp or _now_iso())


def abandon_mission(mission_id, timestamp=None):
    _set_terminal_status(mission_id, STATUS_ABANDONED, timestamp or _now_iso())


def fail_mission(mission_id, timestamp=None):
    _set_terminal_status(mission_id, STATUS_FAILED, timestamp or _now_iso())


def set_reward(mission_id, reward):
    with _lock:
        _conn.execute("UPDATE missions SET reward = ? WHERE mission_id = ?", (reward, mission_id))
        _conn.commit()


def set_reward_if_unset(mission_id, reward):
    """Auto-detected reward from Game.log's "Awarded X aUEC" notification,
    correlated by timing to a "Contract Complete" notification (see
    app.py -- the log never ties the two together by mission_id directly).
    Only ever fills a blank reward; a value the player already entered
    (manually, or from an earlier detection) is never overwritten, so a full
    log replay is always safe to repeat."""
    with _lock:
        _conn.execute(
            "UPDATE missions SET reward = ? WHERE mission_id = ? AND reward IS NULL",
            (reward, mission_id),
        )
        _conn.commit()


def set_reward_banked_amount(mission_id, amount):
    """Bookkeeping for app.py's bank-balance auto-credit: how much of this
    mission's reward has already been added to the bank. Comparing this
    against the mission's current reward on every relevant change is what
    lets that credit be applied exactly once, and self-correct (up or down)
    if the reward is edited or the mission's completed status changes."""
    with _lock:
        _conn.execute(
            "UPDATE missions SET reward_banked_amount = ? WHERE mission_id = ?", (amount, mission_id)
        )
        _conn.commit()


def set_container_size(mission_id, container_size):
    with _lock:
        _conn.execute("UPDATE missions SET container_size = ? WHERE mission_id = ?", (container_size, mission_id))
        # container_size drives how every Dropoff on this mission splits into
        # boxes (get_cargo_manifest) -- changing it recomputes a different
        # breakdown, so any placement made under the old one no longer
        # corresponds to a real box and must be cleared, not left stranded.
        _conn.execute("DELETE FROM cargo_placements WHERE mission_id = ?", (mission_id,))
        _conn.commit()


def set_objective_location(mission_id, objective_id, location, cargo=None, total_scu=None):
    """Player-set/edited details for any objective. Originally added because
    Game.log never names an individual pickup objective's location (handoff
    doc section 23), but also needed on Dropoff objectives: some contracts
    (confirmed on real Pyro missions) never get a "New Objective: Deliver"
    notification for one or more of their dropoffs at all -- Game.log has
    genuinely nothing to parse there, not something a code fix can recover.
    cargo/total_scu are optional. On a Dropoff objective they feed into the
    mission's cargo/SCU totals (see _recompute_mission_cargo_totals); on a
    Pickup objective they're stored the same way but deliberately excluded
    from those totals -- purely a manual note for the player (e.g. what and
    how much was picked up at that station), never double-counted against
    the matching dropoff's SCU."""
    with _lock:
        if cargo is not None or total_scu is not None:
            cargo_type_id = resolve_cargo_type_id(cargo) if cargo else None
            _conn.execute(
                """UPDATE objectives SET destination = ?, cargo = COALESCE(?, cargo),
                   cargo_type_id = COALESCE(?, cargo_type_id), total_scu = COALESCE(?, total_scu)
                   WHERE mission_id = ? AND objective_id = ?""",
                (location, cargo, cargo_type_id, total_scu, mission_id, objective_id),
            )
            _recompute_mission_cargo_totals(mission_id)
            if total_scu is not None:
                # This objective's box breakdown (get_cargo_manifest) is
                # derived from total_scu -- changing it invalidates any
                # placement already made under the old amount.
                _conn.execute(
                    "DELETE FROM cargo_placements WHERE mission_id = ? AND objective_id = ?",
                    (mission_id, objective_id),
                )
        else:
            _conn.execute(
                "UPDATE objectives SET destination = ? WHERE mission_id = ? AND objective_id = ?",
                (location, mission_id, objective_id),
            )
        _conn.commit()


def set_objective_skipped(mission_id, objective_id, skipped):
    """Player override marking an objective as one they don't intend to
    complete -- a pickup that doesn't need a real visit (some Pyro contracts
    are bugged so every pickup's cargo actually lands at the last pickup in
    the list), or a delivery they're deliberately leaving undone (e.g. only
    chasing partial rep, not full contract completion). Purely a UI
    annotation -- never touches the log-driven completion status."""
    with _lock:
        _conn.execute(
            "UPDATE objectives SET skipped = ? WHERE mission_id = ? AND objective_id = ?",
            (1 if skipped else 0, mission_id, objective_id),
        )
        _conn.commit()


def get_known_locations():
    """Distinct location names for a searchable pickup-location picker:
    the hand-curated star system location list (starSystems.json, maintained
    by the player one system at a time) plus anything
    seen in Game.log itself -- real dropoff destinations and the
    pickup/dropoff names in contract titles. The log-derived names are kept
    alongside the reference list because a title/destination string is
    sometimes phrased differently from the canonical name and is still
    worth offering as-is."""
    from reference_data import get_reference_location_names

    with _lock:
        destinations = {
            row["destination"]
            for row in _conn.execute(
                "SELECT DISTINCT destination FROM objectives WHERE destination IS NOT NULL AND destination != ''"
            ).fetchall()
        }
        summaries = _conn.execute(
            "SELECT source_summary, destination_summary FROM missions "
            "WHERE source_summary IS NOT NULL OR destination_summary IS NOT NULL"
        ).fetchall()
    for row in summaries:
        for field in ("source_summary", "destination_summary"):
            for name in (row[field] or "").split(","):
                name = name.strip()
                if name:
                    destinations.add(name)
    destinations.update(get_reference_location_names())
    return sorted(destinations)


def get_active_cargo_load():
    """Total SCU still outstanding across active, non-dismissed missions --
    deliveries not yet completed. This is the cargo space a hauler still
    needs right now, used by the top-bar ship capacity indicator. Once a
    delivery objective is completed it stops counting, since that cargo has
    already left the ship."""
    with _lock:
        row = _conn.execute(
            "SELECT COALESCE(SUM(o.total_scu), 0) AS total FROM objectives o "
            "JOIN missions m ON m.mission_id = o.mission_id "
            "WHERE m.status = ? AND m.dismissed = 0 AND o.status != 'Completed' AND o.total_scu IS NOT NULL",
            (STATUS_ACTIVE,),
        ).fetchone()
    return row["total"] or 0


def _letter_range(start, end):
    return [chr(c) for c in range(ord(start), ord(end) + 1)]


def _decompose_into_standard_boxes(scu):
    """Break an arbitrary SCU amount down into real standard container
    sizes (1/2/4/8/16/24/32), largest-first -- e.g. 3 SCU becomes [2, 1],
    never a fabricated "3 SCU box" that doesn't exist in-game. Since 1 SCU
    is always among the standard sizes, this always sums to exactly scu."""
    sizes = sorted((f["scu"] for f in get_container_footprints()), reverse=True)
    boxes = []
    remaining = scu
    for size in sizes:
        while remaining >= size:
            boxes.append(size)
            remaining -= size
    return boxes


def get_cargo_manifest():
    """One row per physical box still needing to be hauled -- each
    qualifying Dropoff objective's total_scu split into boxes using the
    mission's chosen container_size (same math as the dashboard's
    boxBreakdownText box-breakdown line: full container_size-sized boxes,
    plus whatever's left over). The Container size dropdown only ever
    offers real standard sizes (1/2/4/8/16/24/32 SCU), so every full box is
    already a real container -- but a leftover remainder (e.g. 20 SCU / 8
    SCU container = 2 full boxes + 4 left over) is not itself a real
    container size in general, so it's decomposed into real standard sizes
    too (see _decompose_into_standard_boxes) rather than placed on the grid
    as a box that doesn't actually exist. Mirrors get_active_cargo_load's
    exact filter -- Active, non-dismissed missions, objectives not yet
    Completed -- since this is the same "cargo still on the ship" set, just
    broken into placeable units for the Cargo Layout page. A dropoff
    without container_size set can't be split into boxes, so it's skipped
    entirely rather than guessed at."""
    with _lock:
        rows = _conn.execute(
            "SELECT o.mission_id AS mission_id, o.objective_id AS objective_id, o.cargo AS cargo, "
            "o.total_scu AS total_scu, o.destination AS destination, "
            "m.display_title AS display_title, m.container_size AS container_size "
            "FROM objectives o JOIN missions m ON m.mission_id = o.mission_id "
            "WHERE m.status = ? AND m.dismissed = 0 AND o.status != 'Completed' "
            "AND o.total_scu IS NOT NULL AND o.objective_type = ? "
            "ORDER BY o.mission_id, o.objective_id",
            (STATUS_ACTIVE, OBJECTIVE_TYPE_DROPOFF),
        ).fetchall()

    boxes = []
    for r in rows:
        container_size = r["container_size"]
        if not container_size:
            continue
        total_scu = r["total_scu"]
        full_boxes = total_scu // container_size
        remainder = total_scu % container_size
        box_scus = [container_size] * full_boxes
        if remainder > 0:
            box_scus.extend(_decompose_into_standard_boxes(remainder))
        for box_index, box_scu in enumerate(box_scus):
            boxes.append(
                {
                    "mission_id": r["mission_id"],
                    "objective_id": r["objective_id"],
                    "box_index": box_index,
                    "box_scu": box_scu,
                    "display_title": r["display_title"],
                    "destination": r["destination"],
                    "cargo": r["cargo"],
                }
            )
    return boxes


def get_cargo_placements(ship_id):
    with _lock:
        rows = _conn.execute(
            "SELECT * FROM cargo_placements WHERE ship_id = ? ORDER BY id", (ship_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def _placement_stack_heights(ship_id, exclude=None):
    """{(zone_name, length_pos, width_pos): height already occupied} across
    every current placement for this ship, optionally excluding one box
    (its own prior placement, when re-placing/moving it). Covers every cell
    each placement's footprint actually spans -- not just its anchor cell --
    so a box whose far side reaches into a neighboring cell is still
    correctly seen as occupying it."""
    with _lock:
        rows = _conn.execute(
            "SELECT mission_id, objective_id, box_index, box_scu, zone_name, length_pos, width_pos, height_pos "
            "FROM cargo_placements WHERE ship_id = ?",
            (ship_id,),
        ).fetchall()

    stack_heights = {}
    for row in rows:
        if exclude and (row["mission_id"], row["objective_id"], row["box_index"]) == exclude:
            continue
        footprint = resolve_container_footprint(row["box_scu"])
        if footprint is None:
            continue
        top = (row["height_pos"] or 0) + footprint["height"]
        length_start = row["length_pos"]
        width_start = row["width_pos"]
        for dl in range(footprint["length"]):
            length_pos = chr(ord(length_start) + dl)
            for dw in range(footprint["width"]):
                width_pos = chr(ord(width_start) + dw)
                key = (row["zone_name"], length_pos, width_pos)
                stack_heights[key] = max(stack_heights.get(key, 0), top)
    return stack_heights


def place_cargo_box(ship_id, mission_id, objective_id, box_index, box_scu, zone_name, length_pos, width_pos, height_pos=None):
    """Validates the box's real footprint (see resolve_container_footprint)
    fits inside the named zone's bounds, and that every floor cell it covers
    has enough remaining height clearance alongside whatever's already
    placed there -- then upserts. height_pos, when omitted, is computed as
    the lowest level that clears every covered cell (boxes stack directly on
    what's already there, never floating with a gap beneath). Returns
    {"error": ...} on any validation failure -- never silently clips or
    overlaps a box into a space it doesn't fit."""
    zones = get_ship_cargo_grid(ship_id)
    if not zones:
        return {"error": "Unknown ship or ship has no cargo grid defined"}
    zone = next((z for z in zones if z["name"] == zone_name), None)
    if zone is None:
        return {"error": f"Unknown zone: {zone_name}"}

    footprint = resolve_container_footprint(box_scu)
    if footprint is None:
        return {"error": "No container footprint data available"}

    length_range = _letter_range(zone["length_start"], zone["length_end"])
    width_range = _letter_range(zone["width_start"], zone["width_end"])
    if length_pos not in length_range or width_pos not in width_range:
        return {"error": "Position outside zone bounds"}
    l_start = length_range.index(length_pos)
    w_start = width_range.index(width_pos)
    if l_start + footprint["length"] > len(length_range) or w_start + footprint["width"] > len(width_range):
        return {"error": "Box does not fit within zone bounds at this position"}

    covered_cells = [
        (zone_name, length_range[l_start + dl], width_range[w_start + dw])
        for dl in range(footprint["length"])
        for dw in range(footprint["width"])
    ]

    stack_heights = _placement_stack_heights(ship_id, exclude=(mission_id, objective_id, box_index))

    resolved_height_pos = height_pos
    if resolved_height_pos is None:
        resolved_height_pos = max((stack_heights.get(cell, 0) for cell in covered_cells), default=0)

    for cell in covered_cells:
        if resolved_height_pos + footprint["height"] > zone["height"]:
            return {"error": "Not enough height clearance at this position"}
        if stack_heights.get(cell, 0) > resolved_height_pos:
            return {"error": "Position is already occupied at this height"}

    with _lock:
        _conn.execute(
            """INSERT INTO cargo_placements
               (ship_id, mission_id, objective_id, box_index, box_scu, zone_name, length_pos, width_pos, height_pos)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(mission_id, objective_id, box_index) DO UPDATE SET
                 ship_id = excluded.ship_id, box_scu = excluded.box_scu, zone_name = excluded.zone_name,
                 length_pos = excluded.length_pos, width_pos = excluded.width_pos, height_pos = excluded.height_pos""",
            (ship_id, mission_id, objective_id, box_index, box_scu, zone_name, length_pos, width_pos, resolved_height_pos),
        )
        _conn.commit()

    return {"ok": True, "height_pos": resolved_height_pos}


def remove_cargo_placement(ship_id, mission_id, objective_id, box_index):
    with _lock:
        _conn.execute(
            "DELETE FROM cargo_placements WHERE ship_id = ? AND mission_id = ? AND objective_id = ? AND box_index = ?",
            (ship_id, mission_id, objective_id, box_index),
        )
        _conn.commit()


def clear_cargo_placements(ship_id):
    with _lock:
        _conn.execute("DELETE FROM cargo_placements WHERE ship_id = ?", (ship_id,))
        _conn.commit()


def _orthogonal_neighbors(zone_name, length_pos, width_pos, length_range, width_range):
    l_idx = length_range.index(length_pos)
    w_idx = width_range.index(width_pos)
    neighbors = []
    for dl, dw in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nl, nw = l_idx + dl, w_idx + dw
        if 0 <= nl < len(length_range) and 0 <= nw < len(width_range):
            neighbors.append((zone_name, length_range[nl], width_range[nw]))
    return neighbors


def _cells_free_for_contract(covered, cell_owner, mission_id, zone_name, length_range, width_range):
    """True if every covered cell, and every cell orthogonally touching one,
    is either unclaimed or already claimed by this same contract. Keeps two
    different contracts' boxes from ever landing edge-to-edge during
    auto-arrange, so it's always visually obvious where one contract's
    cargo ends and another's begins -- at the cost of some packing
    efficiency (a contract's own boxes can still pack/stack as tight as
    they like)."""
    covered_set = set(covered)
    for cell in covered:
        owner = cell_owner.get(cell)
        if owner is not None and owner != mission_id:
            return False
        _, length_pos, width_pos = cell
        for neighbor in _orthogonal_neighbors(zone_name, length_pos, width_pos, length_range, width_range):
            if neighbor in covered_set:
                continue
            owner = cell_owner.get(neighbor)
            if owner is not None and owner != mission_id:
                return False
    return True


def _insert_cargo_placement(ship_id, box, zone_name, length_pos, width_pos, height_pos):
    with _lock:
        _conn.execute(
            """INSERT INTO cargo_placements
               (ship_id, mission_id, objective_id, box_index, box_scu, zone_name, length_pos, width_pos, height_pos)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ship_id, box["mission_id"], box["objective_id"], box["box_index"], box["box_scu"], zone_name, length_pos, width_pos, height_pos),
        )
        _conn.commit()


def _find_spot_in_zone(zone, footprint, stack_heights, cell_owner, mission_id):
    """The first (raster-order) position in this zone where footprint fits:
    within height clearance and not touching a different contract's boxes
    (see _cells_free_for_contract). Returns (length_pos, width_pos,
    height_pos, covered_cells), or None."""
    length_range = _letter_range(zone["length_start"], zone["length_end"])
    width_range = _letter_range(zone["width_start"], zone["width_end"])
    if footprint["length"] > len(length_range) or footprint["width"] > len(width_range):
        return None
    for l_start in range(len(length_range) - footprint["length"] + 1):
        for w_start in range(len(width_range) - footprint["width"] + 1):
            covered = [
                (zone["name"], length_range[l_start + dl], width_range[w_start + dw])
                for dl in range(footprint["length"])
                for dw in range(footprint["width"])
            ]
            if not _cells_free_for_contract(covered, cell_owner, mission_id, zone["name"], length_range, width_range):
                continue
            base = max((stack_heights.get(c, 0) for c in covered), default=0)
            if base + footprint["height"] <= zone["height"]:
                return (length_range[l_start], width_range[w_start], base, covered)
    return None


def auto_arrange_cargo(ship_id):
    """Clears this ship's current placements and repacks the full manifest
    from scratch, one contract at a time (biggest contract -- by total
    footprint volume -- first): each contract's own boxes are placed
    largest-first, and every zone is tried in order to find one that can
    hold the *entire* contract before splitting it across zones at all --
    scattering one contract's cargo across zones when a single zone would
    fit all of it is exactly the messy layout this avoids. Only a contract
    too big for any single zone falls back to filling zones one at a time,
    each as full as possible before spilling into the next, and even then
    never touches a different contract's boxes (see _cells_free_for_contract).
    A simple, deterministic packer -- not guaranteed optimal, but never
    overlaps or exceeds a zone's real bounds. Boxes that don't fit anywhere
    are returned as unplaced rather than forced in somewhere invalid."""
    zones = get_ship_cargo_grid(ship_id)
    if not zones:
        return {"error": "Unknown ship or ship has no cargo grid defined"}

    manifest = get_cargo_manifest()
    boxes_by_contract = {}
    for b in manifest:
        footprint = resolve_container_footprint(b["box_scu"])
        if footprint is not None:
            boxes_by_contract.setdefault(b["mission_id"], []).append((b, footprint))

    def volume(entries):
        return sum(fp["length"] * fp["width"] * fp["height"] for _, fp in entries)

    contracts = sorted(boxes_by_contract.items(), key=lambda kv: volume(kv[1]), reverse=True)
    for _, entries in contracts:
        entries.sort(key=lambda be: be[1]["length"] * be[1]["width"] * be[1]["height"], reverse=True)

    with _lock:
        _conn.execute("DELETE FROM cargo_placements WHERE ship_id = ?", (ship_id,))
        _conn.commit()

    stack_heights = {}
    cell_owner = {}
    placed = []
    unplaced = []

    for mission_id, entries in contracts:
        # Try every zone as a candidate to hold this contract's boxes in
        # full, on a throwaway copy of the occupancy state -- only commit
        # the first zone where all of them fit.
        committed = None
        for zone in zones:
            trial_stack = dict(stack_heights)
            trial_owner = dict(cell_owner)
            trial_placements = []
            for box, footprint in entries:
                spot = _find_spot_in_zone(zone, footprint, trial_stack, trial_owner, mission_id)
                if spot is None:
                    trial_placements = None
                    break
                length_pos, width_pos, height_pos, covered = spot
                for c in covered:
                    trial_stack[c] = height_pos + footprint["height"]
                    trial_owner[c] = mission_id
                trial_placements.append((box, footprint, zone["name"], length_pos, width_pos, height_pos))
            if trial_placements is not None:
                committed = (trial_placements, trial_stack, trial_owner)
                break

        if committed is not None:
            trial_placements, stack_heights, cell_owner = committed
            for box, footprint, zone_name, length_pos, width_pos, height_pos in trial_placements:
                _insert_cargo_placement(ship_id, box, zone_name, length_pos, width_pos, height_pos)
                placed.append({**box, "zone_name": zone_name, "length_pos": length_pos, "width_pos": width_pos, "height_pos": height_pos})
            continue

        # No single zone holds the whole contract -- fill zones one at a
        # time (as full as possible) rather than interleaving with other
        # contracts' boxes, so the split is at least along zone boundaries,
        # not scattered.
        for box, footprint in entries:
            location = None
            for zone in zones:
                spot = _find_spot_in_zone(zone, footprint, stack_heights, cell_owner, mission_id)
                if spot is not None:
                    length_pos, width_pos, height_pos, covered = spot
                    location = (zone["name"], length_pos, width_pos, height_pos, covered)
                    break
            if location is None:
                unplaced.append(box)
                continue
            zone_name, length_pos, width_pos, height_pos, covered = location
            for c in covered:
                stack_heights[c] = height_pos + footprint["height"]
                cell_owner[c] = mission_id
            _insert_cargo_placement(ship_id, box, zone_name, length_pos, width_pos, height_pos)
            placed.append({**box, "zone_name": zone_name, "length_pos": length_pos, "width_pos": width_pos, "height_pos": height_pos})

    return {"placed": placed, "unplaced_count": len(unplaced)}


def manual_set_status(mission_id, status, timestamp=None):
    """User-driven status override from the cleanup UI (e.g. archiving a
    stale mission left over from an earlier session). Unlike the log-driven
    _set_terminal_status(), this always applies -- the player is explicitly
    correcting the record, not replaying a possibly-stale log event."""
    ts = timestamp or _now_iso()
    with _lock:
        if status == STATUS_ACTIVE:
            _conn.execute(
                "UPDATE missions SET status = ?, completed_at = NULL, last_seen_at = ? WHERE mission_id = ?",
                (status, ts, mission_id),
            )
        else:
            _conn.execute(
                "UPDATE missions SET status = ?, completed_at = COALESCE(completed_at, ?), last_seen_at = ? "
                "WHERE mission_id = ?",
                (status, ts, ts, mission_id),
            )
            # Same reasoning as _set_terminal_status: leaving Active can skip
            # the per-delivery cleanup complete_objective() would have done.
            _conn.execute("DELETE FROM cargo_placements WHERE mission_id = ?", (mission_id,))
        _conn.commit()


def dismiss_mission(mission_id, timestamp=None):
    """Hide a mission from the dashboard without deleting its row. A hard
    delete would be undone on the next full log replay (e.g. next app start)
    since the Contract Accepted line is still in Game.log history -- and the
    handoff doc explicitly wants Mission IDs kept for debugging/reconciliation
    (section 34). Dismissed missions are simply excluded from normal queries."""
    ts = timestamp or _now_iso()
    with _lock:
        _conn.execute(
            "UPDATE missions SET dismissed = 1, last_seen_at = ? WHERE mission_id = ?", (ts, mission_id)
        )
        # A dismissed mission's cargo no longer appears in the manifest, so
        # any Cargo Layout placement for it would be orphaned/stale.
        _conn.execute("DELETE FROM cargo_placements WHERE mission_id = ?", (mission_id,))
        _conn.commit()


def get_mission(mission_id):
    with _lock:
        row = _conn.execute("SELECT * FROM missions WHERE mission_id = ?", (mission_id,)).fetchone()
        if row is None:
            return None
        mission = dict(row)
        mission["objectives"] = get_objectives(mission_id)
    return mission


def get_objectives(mission_id):
    with _lock:
        rows = _conn.execute(
            "SELECT * FROM objectives WHERE mission_id = ? ORDER BY objective_id", (mission_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_missions(status=None, include_dismissed=False):
    with _lock:
        clauses = [] if include_dismissed else ["dismissed = 0"]
        params = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = _conn.execute(f"SELECT * FROM missions {where} ORDER BY accepted_at DESC", params).fetchall()
        missions = [dict(r) for r in rows]
        for mission in missions:
            mission["objectives"] = get_objectives(mission["mission_id"])
    return missions


def get_missions_grouped():
    grouped = {"active": [], "completed": [], "abandoned": [], "failed": []}
    for mission in get_missions():
        grouped.setdefault(mission["status"].lower(), []).append(mission)
    return grouped


def get_stats():
    with _lock:
        rows = _conn.execute("SELECT status, total_scu, reward FROM missions WHERE dismissed = 0").fetchall()
    counts = {"active": 0, "completed": 0, "abandoned": 0, "failed": 0}
    completed_scu = 0
    reward_total = 0
    reward_scu_for_avg = 0
    active_reward_total = 0
    for r in rows:
        key = r["status"].lower()
        if key in counts:
            counts[key] += 1
        if r["status"] == STATUS_COMPLETED:
            completed_scu += r["total_scu"] or 0
            # Reward stats only ever reflect completed contracts -- a reward
            # entered on an Active/Abandoned/Failed mission (e.g. a partial
            # payout the player recorded manually) is real data worth keeping
            # on that mission's card, but shouldn't count toward "earnings".
            if r["reward"]:
                reward_total += r["reward"]
                reward_scu_for_avg += r["total_scu"] or 0
        elif r["status"] == STATUS_ACTIVE and r["reward"]:
            # Manually-entered rewards on still-active contracts -- shown
            # separately as "pending", never mixed into completed earnings.
            active_reward_total += r["reward"]
    average_reward_per_scu = round(reward_total / reward_scu_for_avg, 2) if reward_scu_for_avg else None
    return {
        "active_contracts": counts["active"],
        "accepted_contracts": len(rows),
        "completed_contracts": counts["completed"],
        "abandoned_contracts": counts["abandoned"],
        "failed_contracts": counts["failed"],
        "completed_scu": completed_scu,
        "reward_total": reward_total,
        "active_reward_total": active_reward_total,
        "average_reward_per_scu": average_reward_per_scu,
    }


def get_earnings_by_day():
    """Completed, non-dismissed missions bucketed by calendar day -- the date
    portion of completed_at (an ISO 8601 string like
    "2026-08-24T18:10:41.414Z"), taken with a plain string slice rather than
    a SQLite date function, matching how every other ISO timestamp in this
    codebase is handled. Reward/SCU rules mirror get_stats() exactly: a
    completed mission always adds to that day's contract count and SCU, but
    only contributes to reward_total (and the SCU used for that day's
    aUEC/SCU average) if it actually has a reward -- a day with
    completed-but-unpaid contracts still shows up, just without reward
    credit from those rows."""
    with _lock:
        rows = _conn.execute(
            "SELECT completed_at, total_scu, reward FROM missions "
            "WHERE status = ? AND dismissed = 0 AND completed_at IS NOT NULL AND completed_at != ''",
            (STATUS_COMPLETED,),
        ).fetchall()

    days = {}
    for r in rows:
        day = r["completed_at"][:10]
        bucket = days.setdefault(
            day, {"day": day, "contracts_completed": 0, "scu_delivered": 0, "reward_total": 0, "_reward_scu": 0}
        )
        bucket["contracts_completed"] += 1
        bucket["scu_delivered"] += r["total_scu"] or 0
        if r["reward"]:
            bucket["reward_total"] += r["reward"]
            bucket["_reward_scu"] += r["total_scu"] or 0

    result = []
    for bucket in days.values():
        bucket["auec_per_scu"] = (
            round(bucket["reward_total"] / bucket["_reward_scu"], 2) if bucket["_reward_scu"] else None
        )
        del bucket["_reward_scu"]
        result.append(bucket)
    result.sort(key=lambda b: b["day"], reverse=True)
    return result


def get_location_scu_stats():
    """Two SCU numbers per location name:

    - delivered_scu: reliable and directly known -- sum of completed,
      non-skipped Dropoff objectives' total_scu, grouped by destination,
      restricted to non-dismissed missions. Deliberately NOT restricted to
      fully-completed missions -- a dropoff that's already Completed counts
      even if the rest of a multi-leg contract is still Active, since that
      cargo really did land there.
    - picked_up_scu: derived, never directly logged -- Game.log never names
      an individual pickup's own SCU, and the manual pickup-location UI
      doesn't capture it either. For a mission with exactly one *effective*
      Pickup objective (skipped = 0 -- some contracts list multiple pickups
      where only one is real and the rest get marked skipped by the
      player), that single pickup's location is credited with the mission's
      completed Dropoff SCU. Missions with zero or 2+ effective pickups, or
      whose one pickup has no location set, are excluded entirely from
      picked_up_scu -- a deliberate simplification the UI must keep visible
      as a caveat, never silently smoothed over."""
    with _lock:
        rows = _conn.execute(
            "SELECT o.mission_id AS mission_id, o.objective_type AS objective_type, "
            "o.destination AS destination, o.total_scu AS total_scu, "
            "o.status AS objective_status, o.skipped AS skipped "
            "FROM objectives o JOIN missions m ON m.mission_id = o.mission_id "
            "WHERE m.dismissed = 0 AND o.objective_type IN (?, ?)",
            (OBJECTIVE_TYPE_PICKUP, OBJECTIVE_TYPE_DROPOFF),
        ).fetchall()

    locations = {}

    def bucket(name):
        return locations.setdefault(name, {"location": name, "delivered_scu": 0, "picked_up_scu": 0})

    dropoff_scu_by_mission = {}
    pickups_by_mission = {}

    for r in rows:
        if r["objective_type"] == OBJECTIVE_TYPE_DROPOFF:
            if (
                r["objective_status"] == STATUS_COMPLETED
                and not r["skipped"]
                and r["destination"]
                and r["total_scu"] is not None
            ):
                bucket(r["destination"])["delivered_scu"] += r["total_scu"]
                dropoff_scu_by_mission[r["mission_id"]] = (
                    dropoff_scu_by_mission.get(r["mission_id"], 0) + r["total_scu"]
                )
        elif r["objective_type"] == OBJECTIVE_TYPE_PICKUP:
            if not r["skipped"]:
                pickups_by_mission.setdefault(r["mission_id"], []).append(r["destination"])

    for mission_id, destinations in pickups_by_mission.items():
        if len(destinations) != 1:
            continue
        destination = destinations[0]
        if not destination:
            continue
        scu = dropoff_scu_by_mission.get(mission_id, 0)
        if scu:
            bucket(destination)["picked_up_scu"] += scu

    return sorted(locations.values(), key=lambda b: b["location"].lower())


def get_active_travel_locations():
    """Every place you still need to physically visit for your currently
    active contracts -- a route-planning list ("where do I need to go
    next"), not lifetime statistics. Only Active, non-dismissed missions'
    not-yet-completed, non-skipped Pickup/Dropoff objectives with a
    destination on record are included: once a stop is done, or a mission
    completes/is abandoned/dismissed, it drops off this list on its own."""
    with _lock:
        rows = _conn.execute(
            "SELECT o.objective_type AS objective_type, o.destination AS destination, "
            "o.cargo AS cargo, o.total_scu AS total_scu, "
            "m.mission_id AS mission_id, m.display_title AS display_title, m.accepted_at AS accepted_at "
            "FROM objectives o JOIN missions m ON m.mission_id = o.mission_id "
            "WHERE m.status = ? AND m.dismissed = 0 AND o.status != 'Completed' AND o.skipped = 0 "
            "AND o.destination IS NOT NULL AND o.destination != '' "
            "AND o.objective_type IN (?, ?)",
            (STATUS_ACTIVE, OBJECTIVE_TYPE_PICKUP, OBJECTIVE_TYPE_DROPOFF),
        ).fetchall()

    def build(objective_type):
        locations = {}
        for r in rows:
            if r["objective_type"] != objective_type:
                continue
            bucket = locations.setdefault(r["destination"], {"location": r["destination"], "stops": []})
            bucket["stops"].append(
                {
                    "mission_id": r["mission_id"],
                    "display_title": r["display_title"] or "(untitled contract)",
                    "accepted_at": r["accepted_at"],
                    "cargo": r["cargo"],
                    "total_scu": r["total_scu"],
                }
            )
        return sorted(locations.values(), key=lambda b: b["location"].lower())

    return {
        "pickups": build(OBJECTIVE_TYPE_PICKUP),
        "deliveries": build(OBJECTIVE_TYPE_DROPOFF),
    }
