import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
import scwiki_sync  # noqa: E402


class SyncIfStaleSchedulingTests(unittest.TestCase):
    def setUp(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.remove(path)
        self._config_path_patcher = patch.object(config, "CONFIG_PATH", path)
        self._config_path_patcher.start()
        self.config_path = path

    def tearDown(self):
        self._config_path_patcher.stop()
        if os.path.exists(self.config_path):
            os.remove(self.config_path)

    def test_never_synced_triggers_a_background_sync(self):
        cfg = config.default_config()
        cfg["reference_data_synced_at"] = None
        config.save_config(cfg)

        with patch("threading.Thread") as mock_thread:
            scwiki_sync.sync_if_stale()
            mock_thread.assert_called_once()

    def test_recently_synced_does_not_trigger(self):
        cfg = config.default_config()
        cfg["reference_data_synced_at"] = time.time()
        config.save_config(cfg)

        with patch("threading.Thread") as mock_thread:
            scwiki_sync.sync_if_stale()
            mock_thread.assert_not_called()

    def test_stale_synced_at_triggers_again(self):
        cfg = config.default_config()
        cfg["reference_data_synced_at"] = time.time() - scwiki_sync.SYNC_INTERVAL_SECONDS - 60
        config.save_config(cfg)

        with patch("threading.Thread") as mock_thread:
            scwiki_sync.sync_if_stale()
            mock_thread.assert_called_once()

    def test_corrupt_timestamp_is_treated_as_stale(self):
        cfg = config.default_config()
        cfg["reference_data_synced_at"] = "not-a-number"
        config.save_config(cfg)

        with patch("threading.Thread") as mock_thread:
            scwiki_sync.sync_if_stale()
            mock_thread.assert_called_once()


class AtomicWriteTests(unittest.TestCase):
    def test_write_json_atomic_leaves_no_tmp_file(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            scwiki_sync._write_json_atomic(path, [{"a": 1}])
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), [{"a": 1}])
            self.assertFalse(os.path.exists(path + ".tmp"))
        finally:
            if os.path.exists(path):
                os.remove(path)


class SyncFailureIsNonFatalTests(unittest.TestCase):
    def test_fetch_failure_does_not_raise_and_does_not_update_timestamp(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.remove(path)
        with patch.object(config, "CONFIG_PATH", path):
            cfg = config.default_config()
            config.save_config(cfg)

            with patch.object(scwiki_sync, "_fetch_all_pages", side_effect=OSError("network down")):
                scwiki_sync._sync_now()  # must not raise

            self.assertIsNone(config.load_config()["reference_data_synced_at"])
        if os.path.exists(path):
            os.remove(path)


if __name__ == "__main__":
    unittest.main()
