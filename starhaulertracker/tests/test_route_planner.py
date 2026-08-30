import itertools
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import database  # noqa: E402
import route_planner  # noqa: E402


class DatabaseTestCase(unittest.TestCase):
    def setUp(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        self.db_path = path
        database.init_db(self.db_path)

    def tearDown(self):
        database.close_db()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)


class GetTravelPointsTests(unittest.TestCase):
    def test_includes_both_bodies_and_locations_sorted(self):
        points = route_planner.get_travel_points("Pyro")
        self.assertIn("Pyro V", points)  # a body
        self.assertIn("Ruin Station", points)  # a location
        self.assertEqual(points, sorted(points))
        self.assertEqual(len(points), len(set(points)))

    def test_unknown_system_returns_empty_list(self):
        self.assertEqual(route_planner.get_travel_points("Stanton"), [])


class HeldKarpAgreesWithBruteForceTests(unittest.TestCase):
    def test_matches_brute_force_on_a_synthetic_graph(self):
        # A small synthetic (non-metric) graph -- exercises the DP itself,
        # independent of any real Star Citizen distance data.
        start, end = "A", "F"
        stops = ["B", "C", "D"]
        dist = {
            ("A", "B"): 5, ("B", "A"): 5,
            ("A", "C"): 9, ("C", "A"): 9,
            ("A", "D"): 2, ("D", "A"): 2,
            ("B", "C"): 1, ("C", "B"): 1,
            ("B", "D"): 7, ("D", "B"): 7,
            ("C", "D"): 3, ("D", "C"): 3,
            ("B", "F"): 6, ("F", "B"): 6,
            ("C", "F"): 4, ("F", "C"): 4,
            ("D", "F"): 8, ("F", "D"): 8,
        }

        best_brute = None
        for perm in itertools.permutations(stops):
            total = dist[(start, perm[0])]
            for a, b in zip(perm, perm[1:]):
                total += dist[(a, b)]
            total += dist[(perm[-1], end)]
            if best_brute is None or total < best_brute:
                best_brute = total

        order, total = route_planner._held_karp(start, end, stops, dist)
        self.assertEqual(total, best_brute)
        self.assertEqual(set(order), set(stops))


class ComputeRouteTests(DatabaseTestCase):
    def _accept(self, mission_id, title="Contract"):
        database.upsert_mission_accepted(mission_id, title, "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

    def _add_dropoff(self, mission_id, objective_id, destination):
        database.upsert_objective(
            mission_id, objective_id, "Dropoff", "Waste", destination, 0, 10, "2026-01-01T00:00:00Z"
        )

    def test_no_active_stops_returns_the_direct_point_to_point_distance(self):
        route = route_planner.compute_route("Pyro", "Ruin Station", "Orbituary")
        self.assertEqual(route["order"], ["Ruin Station", "Orbituary"])
        self.assertEqual(route["total_distance"], 51.95)
        self.assertEqual(route["unreachable"], [])
        self.assertTrue(route["exact"])

    def test_same_start_and_end_with_no_active_stops_is_a_trivial_zero_distance_route(self):
        route = route_planner.compute_route("Pyro", "Ruin Station", "Ruin Station")
        self.assertEqual(route["order"], ["Ruin Station"])
        self.assertEqual(route["legs"], [])
        self.assertEqual(route["total_distance"], 0)

    def test_no_end_and_no_active_stops_is_a_trivial_zero_distance_route(self):
        route = route_planner.compute_route("Pyro", "Ruin Station")
        self.assertEqual(route["order"], ["Ruin Station"])
        self.assertEqual(route["legs"], [])
        self.assertEqual(route["total_distance"], 0)

    def test_computes_the_optimal_route_with_no_fixed_end(self):
        # Regression fixture: brute-force verified against the real Pyro
        # distance graph -- from Ruin Station, visiting Checkmate, Orbituary
        # and Rod's Fuel 'N Supplies with no fixed end comes out to 112.44
        # Gm, ending at Rod's Fuel 'N Supplies (not looping back to Ruin).
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        self._add_dropoff("11111111-1111-1111-1111-111111111111", "dropoff_0", "Checkmate")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Orbituary")
        self._accept("33333333-3333-3333-3333-333333333333", "C")
        self._add_dropoff("33333333-3333-3333-3333-333333333333", "dropoff_0", "Rod's Fuel 'N Supplies")

        route = route_planner.compute_route("Pyro", "Ruin Station")

        self.assertEqual(route["total_distance"], 112.44)
        self.assertEqual(route["order"], ["Ruin Station", "Orbituary", "Checkmate", "Rod's Fuel 'N Supplies"])
        self.assertEqual(route["legs"][-1]["to"], "Rod's Fuel 'N Supplies")

    def test_blank_end_behaves_the_same_as_no_end(self):
        route = route_planner.compute_route("Pyro", "Ruin Station", "")
        self.assertEqual(route["order"], ["Ruin Station"])
        self.assertEqual(route["total_distance"], 0)

    def test_a_delivery_destined_for_the_start_forces_a_round_trip_with_no_end_chosen(self):
        # A delivery to the start itself can't be completed at departure --
        # only by coming back. With no end chosen, the free-endpoint search
        # must still route back to Ruin Station instead of leaving it
        # unvisited just because its name matches the start.
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        self._add_dropoff("11111111-1111-1111-1111-111111111111", "dropoff_0", "Checkmate")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Ruin Station")

        route = route_planner.compute_route("Pyro", "Ruin Station")

        self.assertEqual(route["order"], ["Ruin Station", "Checkmate", "Ruin Station"])
        self.assertEqual(route["total_distance"], 76.73 * 2)
        self.assertEqual(route["stops"]["Ruin Station"][0]["objective_type"], "delivery")

    def test_a_pickup_at_the_start_does_not_force_a_round_trip(self):
        # Unlike a delivery, a pickup at the start is already satisfied by
        # being there at departure -- it must not force an otherwise-free
        # route back to the start.
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        database.record_objective_marker(
            "11111111-1111-1111-1111-111111111111", "pickup_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location("11111111-1111-1111-1111-111111111111", "pickup_0", "Ruin Station")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Checkmate")

        route = route_planner.compute_route("Pyro", "Ruin Station")

        self.assertEqual(route["order"], ["Ruin Station", "Checkmate"])
        self.assertEqual(route["total_distance"], 76.73)

    def test_computes_the_optimal_round_trip_through_active_contract_stops(self):
        # Regression fixture: brute-force verified against the real,
        # player-measured Pyro distance graph (starDistances.json) --
        # Ruin Station round trip visiting Nyx Gateway, Checkmate, Stanton
        # Gateway and Endgame comes out to 363.69 Gm.
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        self._add_dropoff("11111111-1111-1111-1111-111111111111", "dropoff_0", "Nyx Gateway")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Checkmate")
        self._accept("33333333-3333-3333-3333-333333333333", "C")
        self._add_dropoff("33333333-3333-3333-3333-333333333333", "dropoff_0", "Stanton Gateway")
        self._accept("44444444-4444-4444-4444-444444444444", "D")
        self._add_dropoff("44444444-4444-4444-4444-444444444444", "dropoff_0", "Endgame")

        route = route_planner.compute_route("Pyro", "Ruin Station", "Ruin Station")

        self.assertEqual(route["total_distance"], 363.69)
        self.assertEqual(route["order"][0], "Ruin Station")
        self.assertEqual(route["order"][-1], "Ruin Station")
        self.assertEqual(set(route["order"][1:-1]), {"Nyx Gateway", "Checkmate", "Stanton Gateway", "Endgame"})
        self.assertEqual(route["unreachable"], [])
        self.assertTrue(route["exact"])

    def test_computes_the_optimal_one_way_route(self):
        # Regression fixture: Terminus -> Ruin Station visiting Checkmate,
        # Nyx Gateway and Endgame comes out to 309.96 Gm.
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        self._add_dropoff("11111111-1111-1111-1111-111111111111", "dropoff_0", "Checkmate")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Nyx Gateway")
        self._accept("33333333-3333-3333-3333-333333333333", "C")
        self._add_dropoff("33333333-3333-3333-3333-333333333333", "dropoff_0", "Endgame")

        route = route_planner.compute_route("Pyro", "Terminus", "Ruin Station")

        self.assertEqual(route["total_distance"], 309.96)
        self.assertEqual(route["order"][0], "Terminus")
        self.assertEqual(route["order"][-1], "Ruin Station")
        self.assertEqual(set(route["order"][1:-1]), {"Checkmate", "Nyx Gateway", "Endgame"})

    def test_a_stop_with_no_resolvable_distance_is_reported_unreachable_not_guessed(self):
        # Fallow Field (on Pyro IV) has no distance data at all -- confirmed
        # in test_reference_data.py's ResolveDistanceTests as genuinely
        # unmeasured. It must never be silently placed into the order.
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        self._add_dropoff("11111111-1111-1111-1111-111111111111", "dropoff_0", "Orbituary")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Fallow Field")

        route = route_planner.compute_route("Pyro", "Ruin Station", "Ruin Station")

        self.assertEqual(route["unreachable"], ["Fallow Field"])
        self.assertNotIn("Fallow Field", route["order"])
        self.assertEqual(route["order"], ["Ruin Station", "Orbituary", "Ruin Station"])
        self.assertEqual(route["total_distance"], 51.95 * 2)

    def test_stop_details_are_included_for_the_frontend(self):
        self._accept("11111111-1111-1111-1111-111111111111", "Haul it")
        database.upsert_objective(
            "11111111-1111-1111-1111-111111111111", "dropoff_0", "Dropoff", "Carbon", "Orbituary", 0, 24,
            "2026-01-01T00:00:00Z",
        )

        route = route_planner.compute_route("Pyro", "Ruin Station", "Ruin Station")

        stops = route["stops"]["Orbituary"]
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["display_title"], "Haul it")
        self.assertEqual(stops[0]["cargo"], "Carbon")
        self.assertEqual(stops[0]["total_scu"], 24)
        self.assertEqual(stops[0]["objective_type"], "delivery")

    def test_stops_are_tagged_pickup_or_delivery_for_the_frontend(self):
        # The dashboard must never attribute a delivery to the start of the
        # route (you haven't arrived there yet at departure) -- it relies on
        # this tag to filter that out, so it has to survive on every stop.
        self._accept("11111111-1111-1111-1111-111111111111", "A")
        database.record_objective_marker(
            "11111111-1111-1111-1111-111111111111", "pickup_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location("11111111-1111-1111-1111-111111111111", "pickup_0", "Orbituary")
        self._accept("22222222-2222-2222-2222-222222222222", "B")
        self._add_dropoff("22222222-2222-2222-2222-222222222222", "dropoff_0", "Orbituary")

        route = route_planner.compute_route("Pyro", "Ruin Station", "Ruin Station")

        types = {stop["objective_type"] for stop in route["stops"]["Orbituary"]}
        self.assertEqual(types, {"pickup", "delivery"})


if __name__ == "__main__":
    unittest.main()
