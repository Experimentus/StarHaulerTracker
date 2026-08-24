import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from log_watcher import LogWatcher  # noqa: E402


def contract_accepted_line(mission_id):
    return (
        '[Notice] <SHUDEvent_OnNotification> Added notification "Contract Accepted:  Some Title: " '
        f'[12345] SomeQueueMetadata MissionId: [{mission_id}]'
    )


class LogWatcherTests(unittest.TestCase):
    def setUp(self):
        fd, path = tempfile.mkstemp(suffix=".log")
        os.close(fd)
        self.log_path = path
        self.events = []
        self.lock = threading.Lock()
        self.watcher = None

    def tearDown(self):
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher.join(timeout=2)
        if os.path.exists(self.log_path):
            os.remove(self.log_path)

    def _write(self, text, mode="a"):
        with open(self.log_path, mode, encoding="utf-8") as f:
            f.write(text)

    def _on_event(self, event):
        with self.lock:
            self.events.append(event)

    def _wait_for(self, predicate, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                if predicate():
                    return True
            time.sleep(0.05)
        return False

    def test_detects_line_appended_while_running(self):
        self._write("")
        self.watcher = LogWatcher(self.log_path, on_event=self._on_event, poll_interval=0.1)
        self.watcher.start()

        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._write(contract_accepted_line(mission_id) + "\n")

        self.assertTrue(self._wait_for(lambda: len(self.events) == 1))
        self.assertEqual(self.events[0]["type"], "contract_accepted")
        self.assertEqual(self.events[0]["mission_id"], mission_id)

    def test_truncation_triggers_full_rescan_not_data_loss(self):
        # handoff doc section 16: if Game.log shrinks (SC recreated/truncated
        # it after a restart), the watcher must reset and re-read from the
        # start rather than getting stuck at a byte offset past EOF.
        mission_id_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._write(contract_accepted_line(mission_id_a) + "\n")

        self.watcher = LogWatcher(self.log_path, on_event=self._on_event, poll_interval=0.1)
        self.watcher.start()
        self.assertTrue(self._wait_for(lambda: len(self.events) == 1))

        # Simulate Star Citizen replacing Game.log with a fresh session file
        # that replays a (possibly different) accepted contract from the top
        # (handoff doc section 4.2) -- a real restart always has a different
        # session header, so the new content differs from byte 0.
        mission_id_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        self._write(contract_accepted_line(mission_id_b) + "\n", mode="w")

        self.assertTrue(self._wait_for(lambda: len(self.events) == 2, timeout=3.0))
        self.assertEqual(self.events[1]["mission_id"], mission_id_b)


class DedupKeyTests(unittest.TestCase):
    def test_identical_objective_progress_is_deduped(self):
        event = {"type": "delivery_objective", "mission_id": "m1", "objective_id": "o1", "current_scu": 0, "total_scu": 10}
        key1 = LogWatcher._dedup_key(event)
        key2 = LogWatcher._dedup_key(dict(event))
        self.assertEqual(key1, key2)

    def test_progress_change_is_not_deduped(self):
        base = {"type": "delivery_objective", "mission_id": "m1", "objective_id": "o1", "total_scu": 10}
        key1 = LogWatcher._dedup_key({**base, "current_scu": 0})
        key2 = LogWatcher._dedup_key({**base, "current_scu": 5})
        self.assertNotEqual(key1, key2)

    def test_contract_accepted_has_no_in_run_dedup_key(self):
        # Cross-run dedup for replayed "Contract Accepted" is a database
        # concern (idempotent upsert), not an in-memory watcher concern.
        event = {"type": "contract_accepted", "mission_id": "m1"}
        self.assertIsNone(LogWatcher._dedup_key(event))


if __name__ == "__main__":
    unittest.main()
