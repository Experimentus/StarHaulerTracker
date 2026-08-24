import os
import sys
import tempfile
import shutil
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402


class FindStarCitizenFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _make_star_citizen_install(self, relative_parts):
        install_dir = os.path.join(self.tmp_dir, *relative_parts, "StarCitizen")
        os.makedirs(os.path.join(install_dir, "LIVE"))
        with open(os.path.join(install_dir, "LIVE", "Game.log"), "w", encoding="utf-8") as f:
            f.write("")
        return install_dir

    def test_finds_star_citizen_folder_nested_a_few_levels_deep(self):
        # Mirrors a real customized install: "D:\Game\RSI\StarCitizen\LIVE\Game.log".
        expected = self._make_star_citizen_install(["Game", "RSI"])

        found = config._find_star_citizen_folder(self.tmp_dir, depth_remaining=4)

        self.assertEqual(found, expected)

    def test_star_citizen_folder_without_game_log_is_not_matched(self):
        # A "StarCitizen" folder that isn't actually a real install (no
        # LIVE\Game.log inside) must not be reported as a match.
        os.makedirs(os.path.join(self.tmp_dir, "SomeFolder", "StarCitizen", "PTU"))

        found = config._find_star_citizen_folder(self.tmp_dir, depth_remaining=4)

        self.assertIsNone(found)

    def test_respects_depth_limit(self):
        self._make_star_citizen_install(["A", "B", "C", "D", "E"])  # 5 levels deep

        found_too_shallow = config._find_star_citizen_folder(self.tmp_dir, depth_remaining=2)
        found_deep_enough = config._find_star_citizen_folder(self.tmp_dir, depth_remaining=6)

        self.assertIsNone(found_too_shallow)
        self.assertIsNotNone(found_deep_enough)

    def test_skips_known_noise_directories(self):
        # Even if a (contrived) match exists under a skip-listed directory,
        # it must not be found -- these trees are skipped entirely for speed.
        self._make_star_citizen_install(["Windows", "System32"])

        found = config._find_star_citizen_folder(self.tmp_dir, depth_remaining=4)

        self.assertIsNone(found)

    def test_no_star_citizen_anywhere_returns_none(self):
        os.makedirs(os.path.join(self.tmp_dir, "SomeOtherGame"))

        found = config._find_star_citizen_folder(self.tmp_dir, depth_remaining=4)

        self.assertIsNone(found)


if __name__ == "__main__":
    unittest.main()
