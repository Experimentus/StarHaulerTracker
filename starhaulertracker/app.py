"""Flask app: dashboard, JSON API, SSE live updates, and the Game.log watcher."""

import collections
import json
import os
import queue
import sys
import threading
import webbrowser
from datetime import datetime

from flask import Flask, Response, jsonify, redirect, render_template, request, url_for

import config
import database
import reference_data
import route_planner
from log_watcher import STATUS_NOT_CONFIGURED, STATUS_NOT_FOUND, LogWatcher
from models import MISSION_STATUSES, STATUS_COMPLETED, parse_reward_input

app = Flask(__name__)

cfg = config.load_config()
database.init_db(config.DB_PATH)

watcher = None
watcher_lock = threading.Lock()
watcher_status = {"status": STATUS_NOT_FOUND if cfg.get("log_path") else STATUS_NOT_CONFIGURED}
status_lock = threading.Lock()

debug_events = collections.deque(maxlen=300)
debug_lock = threading.Lock()

# "Contract Complete" notifications carry a real mission_id; the "Awarded X
# aUEC" notification that follows a fraction of a second later never does
# (always a null UUID) -- correlated here by proximity in log-timestamp,
# FIFO, since a batch turn-in can complete several missions at once and both
# notification groups are emitted in the same order (confirmed against real
# Game.log). Only ever fills a blank reward (see set_reward_if_unset), so a
# wrong or missed pairing is never worse than today's fully-manual entry.
_pending_reward_missions = []
_REWARD_CORRELATION_WINDOW_SECONDS = 10


def _parse_event_timestamp(ts):
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        return None


class SSEBroadcaster:
    def __init__(self):
        self._clients = []
        self._lock = threading.Lock()

    def register(self):
        q = queue.Queue()
        with self._lock:
            self._clients.append(q)
        return q

    def unregister(self, q):
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def broadcast(self, data):
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            q.put(data)


broadcaster = SSEBroadcaster()


def on_status_change(status):
    with status_lock:
        watcher_status["status"] = status
    broadcaster.broadcast({"kind": "status", "status": status})


def record_debug(entry):
    with debug_lock:
        debug_events.appendleft(entry)


def broadcast_missions(debug_entry=None):
    if debug_entry is not None:
        record_debug(debug_entry)
    broadcaster.broadcast(
        {"kind": "mission_update", "event": debug_entry, "missions": database.get_missions_grouped()}
    )


def sync_bank_credit(mission_id):
    """Keep the bank balance in sync with this mission's reward: credited
    exactly once when it's Completed and has a reward, reversed if the
    reward is cleared or the mission is un-completed, and adjusted by the
    difference if the reward is edited afterward. Comparing against
    reward_banked_amount (rather than a one-shot "already credited" flag)
    makes this safe to call after every status/reward change and idempotent
    if nothing actually changed."""
    global cfg
    mission = database.get_mission(mission_id)
    if mission is None:
        return
    target = mission["reward"] if (mission["status"] == STATUS_COMPLETED and mission["reward"]) else 0
    banked = mission["reward_banked_amount"] or 0
    delta = target - banked
    if delta == 0:
        return

    cfg["bank_balance"] = (cfg.get("bank_balance") or 0) + delta
    config.save_config(cfg)
    database.set_reward_banked_amount(mission_id, target)

    record_debug(
        {
            "time": datetime.now().strftime("%H:%M:%S"),
            "type": "bank_credit",
            "label": f"Bank {'credited' if delta > 0 else 'adjusted'}: {delta:+,} aUEC".replace(",", " "),
            "mission_id": mission_id,
            "objective_id": None,
        }
    )


def sync_all_bank_credits():
    """Startup catch-up pass: cheap and idempotent (see sync_bank_credit), so
    it's safe to run on every launch -- covers missions that were already
    Completed with a reward before this feature existed, or any credit that
    was missed by an interrupted run."""
    for mission in database.get_missions(status=STATUS_COMPLETED, include_dismissed=True):
        sync_bank_credit(mission["mission_id"])


def dispatch_event(event):
    etype = event["type"]
    ts = event.get("timestamp")
    mission_id = event.get("mission_id")
    label = None

    if etype == "contract_accepted":
        is_new = database.upsert_mission_accepted(
            mission_id, event["title"], event["rank"], event["shipment_size"], event["route_summary"], ts
        )
        label = "Contract Accepted" if is_new else "Contract Accepted (restored)"
    elif etype == "delivery_objective":
        database.upsert_objective(
            mission_id,
            event["objective_id"],
            event["objective_type"],
            event["cargo"],
            event["destination"],
            event["current_scu"],
            event["total_scu"],
            ts,
        )
        label = "New Objective"
    elif etype == "objective_completed":
        database.complete_objective(mission_id, event["objective_id"], ts)
        label = "Objective Completed"
    elif etype == "mission_completed":
        database.complete_mission(mission_id, ts)
        sync_bank_credit(mission_id)
        label = "Mission Completed"
    elif etype == "mission_abandoned":
        database.abandon_mission(mission_id, ts)
        sync_bank_credit(mission_id)
        label = "Mission Abandoned"
    elif etype == "mission_failed":
        database.fail_mission(mission_id, ts)
        label = "Mission Failed"
    elif etype == "objective_marker":
        database.record_objective_marker(
            mission_id,
            event["objective_id"],
            event["objective_type"],
            event["generator"],
            event["internal_contract"],
            event["contract_definition_id"],
            event["position_x"],
            event["position_y"],
            event["position_z"],
            event["zone_host_id"],
            ts,
        )
        label = f"Objective Marker ({event['objective_type']})"
    elif etype == "contract_complete_notification":
        ts_dt = _parse_event_timestamp(ts)
        if ts_dt is not None:
            _pending_reward_missions.append((mission_id, ts_dt))
        return
    elif etype == "reward_awarded":
        amount = event["amount"]
        ts_dt = _parse_event_timestamp(ts)
        matched_mission_id = None
        if ts_dt is not None:
            while _pending_reward_missions:
                pending_mission_id, pending_ts = _pending_reward_missions[0]
                if (ts_dt - pending_ts).total_seconds() > _REWARD_CORRELATION_WINDOW_SECONDS:
                    _pending_reward_missions.pop(0)
                    continue
                _pending_reward_missions.pop(0)
                matched_mission_id = pending_mission_id
                break
        if matched_mission_id is None:
            return
        database.set_reward_if_unset(matched_mission_id, amount)
        mission_id = matched_mission_id
        sync_bank_credit(mission_id)
        label = f"Reward Detected: {amount:,} aUEC".replace(",", " ")
    else:
        return

    debug_entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "type": etype,
        "label": label,
        "mission_id": mission_id,
        "objective_id": event.get("objective_id"),
    }
    broadcast_missions(debug_entry)


def start_watcher(log_path):
    global watcher
    with watcher_lock:
        if watcher is not None:
            watcher.stop()
            watcher.join(timeout=2)
            watcher = None
        if not log_path:
            on_status_change(STATUS_NOT_CONFIGURED)
            return
        watcher = LogWatcher(log_path, on_event=dispatch_event, on_status_change=on_status_change)
        watcher.start()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/ships")
def ships_page():
    return render_template("ships.html")


@app.route("/settings", methods=["GET", "POST"])
def settings():
    global cfg
    if request.method == "POST":
        cfg["log_path"] = request.form.get("log_path", "").strip()
        try:
            cfg["port"] = int(request.form.get("port", cfg["port"]))
        except ValueError:
            pass
        cfg["auto_open_browser"] = "auto_open_browser" in request.form
        cfg["start_watching_on_launch"] = "start_watching_on_launch" in request.form
        config.save_config(cfg)
        start_watcher(cfg["log_path"])
        return redirect(url_for("settings", saved=1))
    return render_template("settings.html", cfg=cfg, saved=request.args.get("saved"))


@app.route("/api/detect-log-path")
def api_detect_log_path():
    return jsonify({"log_path": config.detect_star_citizen_log_path()})


@app.route("/debug")
def debug_page():
    with debug_lock:
        events = list(debug_events)
    return render_template("debug.html", events=events)


@app.route("/api/missions")
def api_missions():
    return jsonify(database.get_missions_grouped())


@app.route("/api/stats")
def api_stats():
    return jsonify(database.get_stats())


@app.route("/api/status")
def api_status():
    with status_lock:
        status = dict(watcher_status)
    status["log_path"] = cfg["log_path"]
    return jsonify(status)


@app.route("/api/debug/events")
def api_debug_events():
    with debug_lock:
        return jsonify(list(debug_events))


@app.route("/api/missions/<mission_id>/container_size", methods=["POST"])
def api_set_container_size(mission_id):
    if database.get_mission(mission_id) is None:
        return jsonify({"error": "Mission not found"}), 404
    payload = request.get_json(silent=True) or {}
    raw = payload.get("container_size")
    if raw in (None, ""):
        database.set_container_size(mission_id, None)
        broadcast_missions()
        return jsonify(database.get_mission(mission_id))
    try:
        container_size = int(raw)
        if container_size <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "Container size must be a positive whole number"}), 400
    database.set_container_size(mission_id, container_size)
    broadcast_missions()
    return jsonify(database.get_mission(mission_id))


@app.route("/api/missions/<mission_id>/objectives/<objective_id>/location", methods=["POST", "DELETE"])
def api_set_objective_location(mission_id, objective_id):
    mission = database.get_mission(mission_id)
    if mission is None:
        return jsonify({"error": "Mission not found"}), 404
    objective = next((o for o in mission["objectives"] if o["objective_id"] == objective_id), None)
    if objective is None:
        return jsonify({"error": "Objective not found"}), 404

    if request.method == "DELETE":
        database.set_objective_location(mission_id, objective_id, None)
    else:
        payload = request.get_json(silent=True) or {}
        location = (payload.get("location") or "").strip()
        if not location:
            return jsonify({"error": "Location cannot be empty"}), 400

        cargo = (payload.get("cargo") or "").strip() or None

        raw_scu = payload.get("total_scu")
        total_scu = None
        if raw_scu not in (None, ""):
            try:
                total_scu = int(raw_scu)
                if total_scu < 0:
                    raise ValueError
            except (TypeError, ValueError):
                return jsonify({"error": "SCU must be a non-negative whole number"}), 400

        database.set_objective_location(mission_id, objective_id, location, cargo, total_scu)

    broadcast_missions()
    return jsonify(database.get_mission(mission_id))


@app.route("/api/missions/<mission_id>/objectives/<objective_id>/skip", methods=["POST"])
def api_set_objective_skipped(mission_id, objective_id):
    mission = database.get_mission(mission_id)
    if mission is None:
        return jsonify({"error": "Mission not found"}), 404
    objective = next((o for o in mission["objectives"] if o["objective_id"] == objective_id), None)
    if objective is None:
        return jsonify({"error": "Objective not found"}), 404

    payload = request.get_json(silent=True) or {}
    database.set_objective_skipped(mission_id, objective_id, bool(payload.get("skipped", True)))
    broadcast_missions()
    return jsonify(database.get_mission(mission_id))


@app.route("/api/known-locations")
def api_known_locations():
    return jsonify(database.get_known_locations())


@app.route("/api/known-cargo")
def api_known_cargo():
    return jsonify(reference_data.get_reference_cargo_names())


@app.route("/api/ships")
def api_ships():
    return jsonify(reference_data.get_ships())


@app.route("/history")
def history_page():
    return render_template("history.html")


@app.route("/api/history/earnings")
def api_history_earnings():
    return jsonify(database.get_earnings_by_day())


@app.route("/api/history/locations")
def api_history_locations():
    return jsonify(database.get_location_scu_stats())


@app.route("/api/locations")
def api_locations():
    return jsonify(database.get_active_travel_locations())


@app.route("/api/delivery-route/points")
def api_delivery_route_points():
    return jsonify(route_planner.get_travel_points("Pyro"))


@app.route("/api/delivery-route", methods=["POST"])
def api_delivery_route():
    payload = request.get_json(silent=True) or {}
    start = payload.get("start")
    end = payload.get("end") or None
    if not start:
        return jsonify({"error": "A start location is required"}), 400
    return jsonify(route_planner.compute_route("Pyro", start, end))


@app.route("/api/cargo-load")
def api_cargo_load():
    return jsonify({"used_scu": database.get_active_cargo_load()})


@app.route("/cargo-layout")
def cargo_layout_page():
    return render_template("cargo_layout.html")


@app.route("/api/cargo-layout/ships")
def api_cargo_layout_ships():
    return jsonify(reference_data.get_ships_with_cargo_grids())


@app.route("/api/cargo-layout/<int:ship_id>")
def api_cargo_layout_state(ship_id):
    zones = reference_data.get_ship_cargo_grid(ship_id)
    if zones is None:
        return jsonify({"error": "This ship has no cargo grid defined yet"}), 404
    return jsonify(
        {
            "zones": zones,
            "manifest": database.get_cargo_manifest(),
            "placements": database.get_cargo_placements(ship_id),
            "footprints": reference_data.get_container_footprints(),
        }
    )


@app.route("/api/cargo-layout/<int:ship_id>/place", methods=["POST"])
def api_cargo_layout_place(ship_id):
    payload = request.get_json(silent=True) or {}
    required = ("mission_id", "objective_id", "box_index", "box_scu", "zone_name", "length_pos", "width_pos")
    if any(payload.get(field) is None for field in required):
        return jsonify({"error": "Missing required field"}), 400
    result = database.place_cargo_box(
        ship_id,
        payload["mission_id"],
        payload["objective_id"],
        payload["box_index"],
        payload["box_scu"],
        payload["zone_name"],
        payload["length_pos"],
        payload["width_pos"],
        payload.get("height_pos"),
    )
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)


@app.route("/api/cargo-layout/<int:ship_id>/unplace", methods=["POST"])
def api_cargo_layout_unplace(ship_id):
    payload = request.get_json(silent=True) or {}
    required = ("mission_id", "objective_id", "box_index")
    if any(payload.get(field) is None for field in required):
        return jsonify({"error": "Missing required field"}), 400
    database.remove_cargo_placement(ship_id, payload["mission_id"], payload["objective_id"], payload["box_index"])
    return jsonify({"ok": True})


@app.route("/api/cargo-layout/<int:ship_id>/auto-arrange", methods=["POST"])
def api_cargo_layout_auto_arrange(ship_id):
    result = database.auto_arrange_cargo(ship_id)
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)


@app.route("/api/cargo-layout/<int:ship_id>/clear", methods=["POST"])
def api_cargo_layout_clear(ship_id):
    database.clear_cargo_placements(ship_id)
    return jsonify({"ok": True})


@app.route("/api/bank-balance", methods=["GET", "POST"])
def api_bank_balance():
    global cfg
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        try:
            cfg["bank_balance"] = parse_reward_input(payload.get("bank_balance"))
        except ValueError:
            return jsonify({"error": "Bank balance must be a whole number"}), 400
        config.save_config(cfg)
    return jsonify({"bank_balance": cfg.get("bank_balance")})


@app.route("/api/missions/<mission_id>/reward", methods=["POST"])
def api_set_reward(mission_id):
    if database.get_mission(mission_id) is None:
        return jsonify({"error": "Mission not found"}), 404
    payload = request.get_json(silent=True) or {}
    try:
        reward = parse_reward_input(payload.get("reward"))
    except ValueError:
        return jsonify({"error": "Invalid reward value"}), 400
    database.set_reward(mission_id, reward)
    sync_bank_credit(mission_id)
    broadcast_missions()
    return jsonify(database.get_mission(mission_id))


@app.route("/api/missions/<mission_id>/reward", methods=["DELETE"])
def api_clear_reward(mission_id):
    if database.get_mission(mission_id) is None:
        return jsonify({"error": "Mission not found"}), 404
    database.set_reward(mission_id, None)
    sync_bank_credit(mission_id)
    broadcast_missions()
    return jsonify(database.get_mission(mission_id))


@app.route("/api/missions/<mission_id>/status", methods=["POST"])
def api_set_mission_status(mission_id):
    if database.get_mission(mission_id) is None:
        return jsonify({"error": "Mission not found"}), 404
    payload = request.get_json(silent=True) or {}
    status = payload.get("status")
    if status not in MISSION_STATUSES:
        return jsonify({"error": f"Status must be one of {MISSION_STATUSES}"}), 400
    database.manual_set_status(mission_id, status)
    sync_bank_credit(mission_id)
    broadcast_missions()
    return jsonify(database.get_mission(mission_id))


@app.route("/api/missions/<mission_id>", methods=["DELETE"])
def api_dismiss_mission(mission_id):
    if database.get_mission(mission_id) is None:
        return jsonify({"error": "Mission not found"}), 404
    database.dismiss_mission(mission_id)
    broadcast_missions()
    return jsonify({"dismissed": mission_id})


@app.route("/api/stream")
def api_stream():
    def gen():
        client_queue = broadcaster.register()
        try:
            yield "retry: 3000\n\n"
            while True:
                try:
                    data = client_queue.get(timeout=15)
                    yield f"data: {json.dumps(data)}\n\n"
                except queue.Empty:
                    yield ": heartbeat\n\n"
        finally:
            broadcaster.unregister(client_queue)

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _open_browser(url):
    webbrowser.open(url)


def _run_server():
    app.run(host="127.0.0.1", port=cfg["port"], threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    if sys.stdout is None:
        # Launched via pythonw.exe (no console) -- redirect output to a log
        # file instead of losing it, so a startup problem is still debuggable.
        log_file = open(os.path.join(config.DATA_DIR, "app.log"), "a", encoding="utf-8")
        sys.stdout = log_file
        sys.stderr = log_file

    import scwiki_sync

    scwiki_sync.sync_if_stale()
    sync_all_bank_credits()

    if cfg.get("start_watching_on_launch", True):
        start_watcher(cfg["log_path"])

    launch_url = f"http://localhost:{cfg['port']}"
    if cfg.get("auto_open_browser", True):
        threading.Timer(1.0, _open_browser, args=(launch_url,)).start()

    server_thread = threading.Thread(target=_run_server, daemon=True)
    server_thread.start()

    try:
        from tray import run_tray

        run_tray(launch_url, on_exit=lambda: os._exit(0))
    except ImportError:
        # pystray/Pillow not installed -- just block on the server thread.
        server_thread.join()
