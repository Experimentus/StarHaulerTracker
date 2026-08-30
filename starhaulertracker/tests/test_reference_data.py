import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import reference_data  # noqa: E402


class ReferenceLocationNamesTests(unittest.TestCase):
    def test_returns_sorted_unique_names_from_project_star_systems_json(self):
        # starSystems.json lives at the project root and is maintained by the
        # player, one star system at a time -- this exercises the real file
        # rather than a fixture, since the whole point is to read whatever
        # systems the player has actually curated so far.
        names = reference_data.get_reference_location_names()
        self.assertGreater(len(names), 0)
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("Ruin Station", names)


class ReferenceCargoNamesTests(unittest.TestCase):
    def test_returns_sorted_unique_names_from_project_cargo_types_json(self):
        names = reference_data.get_reference_cargo_names()
        self.assertGreater(len(names), 0)
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("Carbon", names)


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

    def test_includes_price_and_manufacturer(self):
        ships = reference_data.get_ships()
        hull_c = next(s for s in ships if s["name"] == "Hull C")
        self.assertIsInstance(hull_c["price"], int)
        self.assertGreater(hull_c["price"], 0)
        self.assertEqual(hull_c["manufacturer"], "Musashi")

    def test_ships_with_no_purchasable_price_have_null_price(self):
        # Confirmed against the real source file: some ships (e.g. Hull E)
        # only ever show the "not currently sold" placeholder -- must come
        # back as null, never a fabricated price.
        ships = reference_data.get_ships()
        hull_e = next(s for s in ships if s["name"] == "Hull E")
        self.assertIsNone(hull_e["price"])

    def test_includes_non_cargo_ships_with_zero_capacity(self):
        # The full catalog (for the Ships affordability page) is not
        # filtered down to haulers -- that filtering happens client-side for
        # the top-bar picker only.
        ships = reference_data.get_ships()
        self.assertTrue(any(s["cargoCapacity"] == 0 for s in ships))


class ResolveDistanceTests(unittest.TestCase):
    def test_finds_a_recorded_edge_in_either_direction(self):
        forward = reference_data.resolve_distance("Pyro", "Ruin Station", "Orbituary")
        backward = reference_data.resolve_distance("Pyro", "Orbituary", "Ruin Station")
        self.assertEqual(forward, 51.95)
        self.assertEqual(forward, backward)

    def test_distance_from_a_location_to_itself_is_zero(self):
        self.assertEqual(reference_data.resolve_distance("Pyro", "Ruin Station", "Ruin Station"), 0)

    def test_falls_back_to_the_parent_body_distance_for_an_unmeasured_outpost(self):
        # Stags Rut has no distance of its own, but it's recorded as being
        # on Pyro 1, and Pyro 1 <-> Ruin Station is measured -- some
        # contracts deliver to an outpost on a planet, not just station to
        # station, so this fallback is what makes those routable at all.
        self.assertEqual(
            reference_data.resolve_distance("Pyro", "Ruin Station", "Stags Rut"),
            reference_data.resolve_distance("Pyro", "Ruin Station", "Pyro 1"),
        )

    def test_unmeasured_pair_returns_none_rather_than_a_guess(self):
        # Fallow Field is on Pyro IV, but Pyro IV has no distance data at
        # all (not even to the hub stations) -- there's genuinely nothing
        # to fall back to here.
        self.assertIsNone(reference_data.resolve_distance("Pyro", "Ruin Station", "Fallow Field"))

    def test_equivalence_chain_resolves_through_a_co_located_body(self):
        # Bloom has no edge of its own to Checkmate, but Bloom<->Orbituary
        # is a confirmed zero-distance equivalence (same physical point),
        # and Orbituary<->Checkmate is a real measured edge -- Bloom must
        # resolve to that same value, not None. This is a straight
        # substitution (same point, different name), not shortest-path
        # routing through an unrelated real edge.
        self.assertEqual(
            reference_data.resolve_distance("Pyro", "Bloom", "Checkmate"),
            reference_data.resolve_distance("Pyro", "Orbituary", "Checkmate"),
        )

    def test_both_locations_falling_back_to_different_bodies(self):
        # Neither Stags Rut (Pyro 1) nor Arid Reach (Monox) has its own
        # distance, but Pyro 1 <-> Monox does.
        self.assertEqual(
            reference_data.resolve_distance("Pyro", "Stags Rut", "Arid Reach"),
            reference_data.resolve_distance("Pyro", "Pyro 1", "Monox"),
        )

    def test_unknown_system_returns_none(self):
        self.assertIsNone(reference_data.resolve_distance("Stanton", "A", "B"))


if __name__ == "__main__":
    unittest.main()
