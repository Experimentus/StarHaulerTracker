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

from models import STATUS_ACTIVE, STATUS_COMPLETED, STATUS_ABANDONED, STATUS_FAILED, classify_objective_type
from reference_data import resolve_cargo_type_id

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

CREATE INDEX IF NOT EXISTS idx_objectives_mission ON objectives(mission_id);
CREATE INDEX IF NOT EXISTS idx_missions_status ON missions(status);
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


def close_db():
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _split_route(route_summary):
    if not route_summary:
        return None, None
    if "->" in route_summary:
        source, _, destination = route_summary.partition("->")
        return source.strip(" ,") or None, destination.strip(" ,") or None
    return route_summary.strip(" ,") or None, None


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
        _conn.commit()


def _recompute_mission_cargo_totals(mission_id):
    """Mission total_scu/cargo are derived from objective records, never from
    the contract title (handoff doc section 6/22) -- summed per distinct
    objective_id so repeated progress updates never double count."""
    rows = _conn.execute(
        "SELECT cargo, SUM(total_scu) AS scu FROM objectives "
        "WHERE mission_id = ? AND total_scu IS NOT NULL AND cargo IS NOT NULL AND cargo != '' "
        "GROUP BY cargo",
        (mission_id,),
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
        _conn.commit()


def set_objective_location(mission_id, objective_id, location, cargo=None, total_scu=None):
    """Player-set/edited details for any objective. Originally added because
    Game.log never names an individual pickup objective's location (handoff
    doc section 23), but also needed on Dropoff objectives: some contracts
    (confirmed on real Pyro missions) never get a "New Objective: Deliver"
    notification for one or more of their dropoffs at all -- Game.log has
    genuinely nothing to parse there, not something a code fix can recover.
    cargo/total_scu are optional and only meaningful for Dropoff objectives;
    when given, they also feed into the mission's cargo/SCU totals."""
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
    the canonical Star Citizen location list (options.json, maintained by the
    player at the project root) plus anything seen in Game.log itself --
    real dropoff destinations and the pickup/dropoff names in contract
    titles. The log-derived names are kept alongside the reference list
    because a title/destination string is sometimes phrased differently
    from the canonical name and is still worth offering as-is."""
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
