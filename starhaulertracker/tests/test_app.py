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
import database  # noqa: E402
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


class BankBalanceEndpointTests(unittest.TestCase):
    def tearDown(self):
        app_module.cfg["bank_balance"] = None
        config_module.save_config(app_module.cfg)

    def test_set_and_get_bank_balance(self):
        client = app_module.app.test_client()
        res = client.post("/api/bank-balance", json={"bank_balance": "2 500 000"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["bank_balance"], 2500000)

        res2 = client.get("/api/bank-balance")
        self.assertEqual(res2.get_json()["bank_balance"], 2500000)

    def test_invalid_bank_balance_is_rejected(self):
        client = app_module.app.test_client()
        res = client.post("/api/bank-balance", json={"bank_balance": "not a number"})
        self.assertEqual(res.status_code, 400)

    def test_blank_bank_balance_clears_it(self):
        client = app_module.app.test_client()
        client.post("/api/bank-balance", json={"bank_balance": "500000"})
        res = client.post("/api/bank-balance", json={"bank_balance": ""})
        self.assertIsNone(res.get_json()["bank_balance"])


class ShipsPageTests(unittest.TestCase):
    def test_ships_page_renders(self):
        client = app_module.app.test_client()
        res = client.get("/ships")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"ships-table-body", res.data)


class HistoryPageTests(unittest.TestCase):
    def test_history_page_renders(self):
        client = app_module.app.test_client()
        res = client.get("/history")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"history-earnings-table-body", res.data)
        self.assertIn(b"history-locations-table-body", res.data)


class HistoryApiTests(unittest.TestCase):
    def test_api_history_earnings_returns_a_list(self):
        client = app_module.app.test_client()
        res = client.get("/api/history/earnings")
        self.assertEqual(res.status_code, 200)
        self.assertIsInstance(res.get_json(), list)

    def test_api_history_locations_returns_a_list(self):
        client = app_module.app.test_client()
        res = client.get("/api/history/locations")
        self.assertEqual(res.status_code, 200)
        self.assertIsInstance(res.get_json(), list)


class LocationsPageTests(unittest.TestCase):
    def test_dashboard_includes_the_delivery_route_calculator(self):
        # Moved from a standalone /locations page into a Dashboard tab, then
        # from static tables into a route calculator. Start is chosen once in
        # the top bar (base.html), not re-picked on this tab.
        client = app_module.app.test_client()
        res = client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"route-start-readout", res.data)
        self.assertIn(b"route-end-select", res.data)
        self.assertIn(b"route-calculate-btn", res.data)

    def test_base_layout_includes_the_top_bar_start_location_picker(self):
        client = app_module.app.test_client()
        res = client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"start-location-select", res.data)

    def test_api_locations_returns_pickups_and_deliveries(self):
        client = app_module.app.test_client()
        res = client.get("/api/locations")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("pickups", data)
        self.assertIn("deliveries", data)


class DeliveryRouteApiTests(unittest.TestCase):
    def test_points_returns_a_sorted_list_including_a_known_pyro_location(self):
        client = app_module.app.test_client()
        res = client.get("/api/delivery-route/points")
        self.assertEqual(res.status_code, 200)
        points = res.get_json()
        self.assertIsInstance(points, list)
        self.assertIn("Ruin Station", points)
        self.assertEqual(points, sorted(points))

    def test_missing_start_is_rejected(self):
        client = app_module.app.test_client()
        res = client.post("/api/delivery-route", json={"end": "Orbituary"})
        self.assertEqual(res.status_code, 400)

    def test_missing_end_is_allowed_and_finds_its_own_fastest_end(self):
        client = app_module.app.test_client()
        res = client.post("/api/delivery-route", json={"start": "Ruin Station"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["order"][0], "Ruin Station")

    def test_route_between_two_known_points_returns_a_total_distance(self):
        # This test module shares one live database across its whole suite,
        # so other tests' active missions may already contribute required
        # stops here -- assert shape, not an exact total (that's covered by
        # the isolated regression fixtures in test_route_planner.py).
        client = app_module.app.test_client()
        res = client.post("/api/delivery-route", json={"start": "Ruin Station", "end": "Orbituary"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["order"][0], "Ruin Station")
        self.assertEqual(data["order"][-1], "Orbituary")
        self.assertIn("total_distance", data)
        self.assertIn("unreachable", data)


class CargoLayoutTests(unittest.TestCase):
    SHIP_ID = 104  # Ironclad Assault -- real ship with a defined cargo grid

    def test_cargo_layout_page_renders(self):
        client = app_module.app.test_client()
        res = client.get("/cargo-layout")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"cargo-zones", res.data)

    def test_api_ships_returns_only_ships_with_a_cargo_grid(self):
        client = app_module.app.test_client()
        res = client.get("/api/cargo-layout/ships")
        self.assertEqual(res.status_code, 200)
        ids = {s["id"] for s in res.get_json()}
        self.assertIn(self.SHIP_ID, ids)

    def test_api_state_returns_zones_manifest_placements_footprints(self):
        client = app_module.app.test_client()
        res = client.get(f"/api/cargo-layout/{self.SHIP_ID}")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        for key in ("zones", "manifest", "placements", "footprints"):
            self.assertIn(key, data)

    def test_api_state_404s_for_a_ship_with_no_cargo_grid(self):
        client = app_module.app.test_client()
        # id 1 is not one of the ships with a defined cargo grid.
        res = client.get("/api/cargo-layout/1")
        self.assertEqual(res.status_code, 404)

    def test_place_and_unplace_round_trip(self):
        mission_id = "dddddddd-2222-2222-2222-222222222222"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 8, "2026-01-01T00:00:00Z")
        database.set_container_size(mission_id, 8)

        client = app_module.app.test_client()
        res = client.post(
            f"/api/cargo-layout/{self.SHIP_ID}/place",
            json={
                "mission_id": mission_id, "objective_id": "dropoff_a_0", "box_index": 0,
                "box_scu": 8, "zone_name": "Starboard", "length_pos": "A", "width_pos": "A",
            },
        )
        self.assertEqual(res.status_code, 200)

        res = client.post(
            f"/api/cargo-layout/{self.SHIP_ID}/unplace",
            json={"mission_id": mission_id, "objective_id": "dropoff_a_0", "box_index": 0},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_auto_arrange_returns_200(self):
        client = app_module.app.test_client()
        res = client.post(f"/api/cargo-layout/{self.SHIP_ID}/auto-arrange")
        self.assertEqual(res.status_code, 200)
        self.assertIn("placed", res.get_json())


class RewardCorrelationTests(unittest.TestCase):
    """dispatch_event()'s FIFO pairing of "Contract Complete" (real
    mission_id) with the "Awarded X aUEC" that follows (null mission_id) --
    confirmed against real Game.log, including the batch-turn-in case where
    several of each fire in a row."""

    def setUp(self):
        app_module._pending_reward_missions.clear()

    def tearDown(self):
        app_module._pending_reward_missions.clear()

    def _accept(self, mission_id):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00.000Z")

    def test_single_completion_is_matched_to_its_reward(self):
        mission_id = "11111111-1111-1111-1111-111111111111"
        self._accept(mission_id)

        app_module.dispatch_event(
            {"type": "contract_complete_notification", "mission_id": mission_id, "timestamp": "2026-01-01T00:00:01.000Z"}
        )
        app_module.dispatch_event(
            {"type": "reward_awarded", "amount": 101000, "timestamp": "2026-01-01T00:00:01.200Z"}
        )

        self.assertEqual(database.get_mission(mission_id)["reward"], 101000)

    def test_batch_turn_in_pairs_in_fifo_order(self):
        # Real Game.log behavior: all Contract Complete notifications fire
        # first, then all Awarded notifications -- not interleaved.
        mission_a = "5fb899c6-9c93-46d9-9c40-c09684193bc9"
        mission_b = "ad18d8e6-36cf-482f-86f9-573148a84913"
        mission_c = "e7426f3d-02f4-433f-af2e-4c066183d855"
        for m in (mission_a, mission_b, mission_c):
            self._accept(m)

        for m in (mission_a, mission_b, mission_c):
            app_module.dispatch_event(
                {"type": "contract_complete_notification", "mission_id": m, "timestamp": "2026-01-01T00:00:01.000Z"}
            )
        for amount in (101000, 99500, 76750):
            app_module.dispatch_event(
                {"type": "reward_awarded", "amount": amount, "timestamp": "2026-01-01T00:00:01.200Z"}
            )

        self.assertEqual(database.get_mission(mission_a)["reward"], 101000)
        self.assertEqual(database.get_mission(mission_b)["reward"], 99500)
        self.assertEqual(database.get_mission(mission_c)["reward"], 76750)

    def test_award_far_after_a_stale_completion_is_not_matched(self):
        mission_id = "22222222-2222-2222-2222-222222222222"
        self._accept(mission_id)

        app_module.dispatch_event(
            {"type": "contract_complete_notification", "mission_id": mission_id, "timestamp": "2026-01-01T00:00:01.000Z"}
        )
        # Far beyond the correlation window -- e.g. an unrelated mission
        # (RedWind_Hauling doesn't log a reward at all) followed much later
        # by some other mission's reward.
        app_module.dispatch_event(
            {"type": "reward_awarded", "amount": 50000, "timestamp": "2026-01-01T00:05:00.000Z"}
        )

        self.assertIsNone(database.get_mission(mission_id)["reward"])

    def test_reward_never_overwrites_a_value_already_set(self):
        mission_id = "33333333-3333-3333-3333-333333333333"
        self._accept(mission_id)
        database.set_reward(mission_id, 745250)

        app_module.dispatch_event(
            {"type": "contract_complete_notification", "mission_id": mission_id, "timestamp": "2026-01-01T00:00:01.000Z"}
        )
        app_module.dispatch_event(
            {"type": "reward_awarded", "amount": 999, "timestamp": "2026-01-01T00:00:01.200Z"}
        )

        self.assertEqual(database.get_mission(mission_id)["reward"], 745250)


class BankCreditSyncTests(unittest.TestCase):
    """sync_bank_credit()'s delta-based approach: credited once, adjusted
    (up or down) if the reward changes afterward, reversed if the reward is
    cleared or the mission stops being Completed -- and always a no-op if
    nothing about status/reward actually changed."""

    def setUp(self):
        app_module.cfg["bank_balance"] = 0
        config_module.save_config(app_module.cfg)

    def tearDown(self):
        app_module.cfg["bank_balance"] = None
        config_module.save_config(app_module.cfg)

    def _accept(self, mission_id):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00.000Z")

    def test_completing_a_rewarded_mission_credits_the_bank(self):
        mission_id = "44444444-4444-4444-4444-444444444444"
        self._accept(mission_id)
        database.set_reward(mission_id, 100000)

        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")
        app_module.sync_bank_credit(mission_id)

        self.assertEqual(app_module.cfg["bank_balance"], 100000)

    def test_calling_sync_again_with_no_change_does_not_double_credit(self):
        mission_id = "55555555-5555-5555-5555-555555555555"
        self._accept(mission_id)
        database.set_reward(mission_id, 100000)
        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")

        app_module.sync_bank_credit(mission_id)
        app_module.sync_bank_credit(mission_id)
        app_module.sync_bank_credit(mission_id)

        self.assertEqual(app_module.cfg["bank_balance"], 100000)

    def test_editing_the_reward_afterward_adjusts_by_the_difference(self):
        mission_id = "66666666-6666-6666-6666-666666666666"
        self._accept(mission_id)
        database.set_reward(mission_id, 100000)
        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")
        app_module.sync_bank_credit(mission_id)

        database.set_reward(mission_id, 150000)
        app_module.sync_bank_credit(mission_id)

        self.assertEqual(app_module.cfg["bank_balance"], 150000)

    def test_clearing_the_reward_reverses_the_credit(self):
        mission_id = "77777777-7777-7777-7777-777777777777"
        self._accept(mission_id)
        database.set_reward(mission_id, 100000)
        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")
        app_module.sync_bank_credit(mission_id)

        database.set_reward(mission_id, None)
        app_module.sync_bank_credit(mission_id)

        self.assertEqual(app_module.cfg["bank_balance"], 0)

    def test_reverting_to_active_reverses_the_credit(self):
        # e.g. a manual status correction after a mis-detected completion.
        mission_id = "88888888-8888-8888-8888-888888888888"
        self._accept(mission_id)
        database.set_reward(mission_id, 100000)
        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")
        app_module.sync_bank_credit(mission_id)

        database.manual_set_status(mission_id, "Active")
        app_module.sync_bank_credit(mission_id)

        self.assertEqual(app_module.cfg["bank_balance"], 0)

    def test_reward_on_a_non_completed_mission_is_never_credited(self):
        mission_id = "99999999-9999-9999-9999-999999999999"
        self._accept(mission_id)
        database.set_reward(mission_id, 100000)

        app_module.sync_bank_credit(mission_id)

        self.assertEqual(app_module.cfg["bank_balance"], 0)

    def test_multiple_completed_missions_accumulate(self):
        mission_a = "aaaaaaaa-1111-1111-1111-111111111111"
        mission_b = "bbbbbbbb-1111-1111-1111-111111111111"
        for m in (mission_a, mission_b):
            self._accept(m)
            database.set_reward(m, 50000)
            database.complete_mission(m, "2026-01-01T01:00:00.000Z")
            app_module.sync_bank_credit(m)

        self.assertEqual(app_module.cfg["bank_balance"], 100000)

    def test_reward_api_endpoint_credits_the_bank(self):
        mission_id = "cccccccc-1111-1111-1111-111111111111"
        self._accept(mission_id)
        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")

        client = app_module.app.test_client()
        res = client.post(f"/api/missions/{mission_id}/reward", json={"reward": "200000"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(app_module.cfg["bank_balance"], 200000)

    def test_startup_backfill_credits_pre_existing_completed_rewards(self):
        mission_id = "dddddddd-1111-1111-1111-111111111111"
        self._accept(mission_id)
        database.set_reward(mission_id, 300000)
        database.complete_mission(mission_id, "2026-01-01T01:00:00.000Z")
        # No sync_bank_credit call here -- simulating a mission that was
        # already Completed+rewarded before this feature existed.

        app_module.sync_all_bank_credits()

        self.assertEqual(app_module.cfg["bank_balance"], 300000)


if __name__ == "__main__":
    unittest.main()
