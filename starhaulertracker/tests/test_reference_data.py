import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import reference_data  # noqa: E402


class ReferenceLocationNamesTests(unittest.TestCase):
    def test_returns_sorted_unique_names_from_project_options_json(self):
        # options.json lives at the project root and is maintained by the
        # player -- this exercises the real file rather than a fixture, since
        # the whole point is to read whatever the player currently has there.
        names = reference_data.get_reference_location_names()
        self.assertGreater(len(names), 0)
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("Baijini Point", names)


class ResolveCargoTypeIdTests(unittest.TestCase):
    def test_resolves_known_commodity_case_insensitively(self):
        self.assertEqual(reference_data.resolve_cargo_type_id("Waste"), reference_data.resolve_cargo_type_id("waste"))
        self.assertIsNotNone(reference_data.resolve_cargo_type_id("Carbon"))

    def test_unknown_commodity_returns_none_rather_than_guessing(self):
        self.assertIsNone(reference_data.resolve_cargo_type_id("Definitely Not A Real Commodity"))

    def test_blank_returns_none(self):
        self.assertIsNone(reference_data.resolve_cargo_type_id(""))
        self.assertIsNone(reference_data.resolve_cargo_type_id(None))


class GetShipsTests(unittest.TestCase):
    def test_returns_ships_sorted_by_name_with_cargo_capacity(self):
        ships = reference_data.get_ships()
        self.assertGreater(len(ships), 0)
        names = [s["name"] for s in ships]
        self.assertEqual(names, sorted(names))
        for ship in ships:
            self.assertIsInstance(ship["cargoCapacity"], (int, float))
        self.assertIn("Hull C", names)


if __name__ == "__main__":
    unittest.main()
