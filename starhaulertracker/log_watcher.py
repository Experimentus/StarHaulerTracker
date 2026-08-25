"""Background thread that tails Game.log and dispatches normalized events.

On (re)start it does a full replay of the file from byte 0 -- not just a
tail -- so that events emitted while the app was closed are not lost, and so
that a fresh SQLite database gets fully reconstructed from an existing log.
This is safe because every database write in this app is an idempotent
upsert keyed by mission_id (or mission_id+objective_id).

If Game.log shrinks between polls (Star Citizen recreates/truncates the file
on restart), the watcher detects this and rescans from the start again,
per handoff doc section 16. A pure size comparison is not reliable on its
own: if the file is truncated and regrows past its old size between two
polls, size alone looks like a normal append and the new file's opening
lines (e.g. a replayed Contract Accepted) would be silently skipped. To
guard against that race, a small fingerprint of the file's first bytes is
also compared on every poll -- if it no longer matches what was there when
we last opened the file, the file's identity changed and a rescan is forced
regardless of what the size did.
"""

import os
import threading

from parser import parse_line

STATUS_NOT_FOUND = "not_found"
STATUS_WATCHING = "watching"
STATUS_NOT_CONFIGURED = "not_configured"

_HEADER_FINGERPRINT_BYTES = 4096


class LogWatcher(threading.Thread):
    def __init__(self, log_path, on_event, on_status_change=None, poll_interval=1.0):
        super().__init__(daemon=True)
        self.log_path = log_path
        self.on_event = on_event
        self.on_status_change = on_status_change
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._seen = set()

    def stop(self):
        self._stop_event.set()

    def run(self):
        f = None
        last_size = 0
        header = None
        while not self._stop_event.is_set():
            if not os.path.exists(self.log_path):
                if f is not None:
                    f.close()
                    f = None
                self._set_status(STATUS_NOT_FOUND)
                self._stop_event.wait(self.poll_interval)
                continue

            try:
                if f is None:
                    f = open(self.log_path, "r", encoding="utf-8", errors="ignore")
                    last_size = self._process_new_lines(f, from_start=True)
                    header = self._read_header()
                    self._set_status(STATUS_WATCHING)
                    continue

                current_size = os.path.getsize(self.log_path)
                current_header = self._read_header()
                if current_size < last_size or current_header != header:
                    f.close()
                    f = open(self.log_path, "r", encoding="utf-8", errors="ignore")
                    last_size = self._process_new_lines(f, from_start=True)
                    header = current_header
                elif current_size > last_size:
                    last_size = self._process_new_lines(f, from_start=False)
            except OSError:
                if f is not None:
                    f.close()
                    f = None
                self._set_status(STATUS_NOT_FOUND)

            self._stop_event.wait(self.poll_interval)

        if f is not None:
            f.close()

    def _read_header(self):
        try:
            with open(self.log_path, "rb") as fh:
                return fh.read(_HEADER_FINGERPRINT_BYTES)
        except OSError:
            return b""

    def _process_new_lines(self, f, from_start):
        if from_start:
            f.seek(0)
        for raw_line in f:
            line = raw_line.rstrip("\n")
            if line:
                self._dispatch(line)
        return f.tell()

    def _dispatch(self, line):
        event = parse_line(line)
        if event is None:
            return
        key = self._dedup_key(event)
        if key is not None:
            if key in self._seen:
                return
            self._seen.add(key)
        try:
            self.on_event(event)
        except Exception:
            # A bad/unexpected event must never take the watcher thread down.
            pass

    @staticmethod
    def _dedup_key(event):
        """In-run dedup only. Cross-run dedup (e.g. a mission replayed after a
        crash) is handled by idempotent database upserts, not here."""
        etype = event["type"]
        if etype == "delivery_objective":
            return (etype, event["mission_id"], event["objective_id"], event["current_scu"], event["total_scu"])
        if etype in (
            "objective_completed",
            "mission_completed",
            "mission_abandoned",
            "mission_failed",
            "objective_marker",
            "contract_complete_notification",
        ):
            return (etype, event["mission_id"], event.get("objective_id"))
        # "reward_awarded" is deliberately never deduped -- the same aUEC
        # amount can legitimately repeat across different missions (e.g. two
        # separate 101000 aUEC payouts), so content-based dedup would drop a
        # real second event.
        return None

    def _set_status(self, status):
        if self.on_status_change:
            try:
                self.on_status_change(status)
            except Exception:
                pass
