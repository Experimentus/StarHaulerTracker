import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config as config_module  # noqa: E402

_fd, _db_path = tempfile.mkstemp(suffix=".db")
os.close(_fd)
os.remove(_db_path)
config_module.DB_PATH = _db_path

import app as app_module  # noqa: E402
from log_watcher import STATUS_NOT_CONFIGURED, STATUS_NOT_FOUND  # noqa: E402


class StartWatcherConfigurationTests(unittest.TestCase):
    def tearDown(self):
        app_module.start_watcher("")

    def test_empty_log_path_sets_not_configured_status_without_starting_a_thread(self):
        # First-run experience for anyone who cloned the repo: no Game.log
        # path is known yet, and the app must say so clearly rather than
        # silently reporting "not_found" as if it looked and failed.
        app_module.start_watcher("")
        self.assertEqual(app_module.watcher_status["status"], STATUS_NOT_CONFIGURED)
        self.assertIsNone(app_module.watcher)

    def test_nonexistent_but_configured_path_reports_not_found(self):
        app_module.start_watcher(r"Z:\definitely\not\a\real\path\Game.log")
        deadline = time.time() + 2
        while time.time() < deadline and app_module.watcher_status["status"] != STATUS_NOT_FOUND:
            time.sleep(0.05)
        self.assertEqual(app_module.watcher_status["status"], STATUS_NOT_FOUND)
        self.assertIsNotNone(app_module.watcher)


class DetectLogPathEndpointTests(unittest.TestCase):
    def test_returns_log_path_key(self):
        client = app_module.app.test_client()
        res = client.get("/api/detect-log-path")
        self.assertEqual(res.status_code, 200)
        self.assertIn("log_path", res.get_json())


if __name__ == "__main__":
    unittest.main()
