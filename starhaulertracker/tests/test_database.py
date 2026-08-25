import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import database  # noqa: E402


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


class RestoredMissionTests(DatabaseTestCase):
    def test_contract_accepted_twice_with_same_mission_id_is_not_duplicated(self):
        # handoff doc section 4.2: Star Citizen can replay "Contract Accepted"
        # for an already-active mission after a crash/restart. This must
        # update the existing row, never create a second one or reset status.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"

        created_first = database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        created_second = database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T01:00:00Z")

        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(len(database.get_missions()), 1)

    def test_restored_active_mission_keeps_original_accepted_at(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-02T00:00:00Z")

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["accepted_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(mission["status"], "Active")

    def test_title_is_filled_in_when_marker_created_a_placeholder_row_first(self):
        # In the real Game.log, CLocalMissionPhaseMarker::CreateMarker for a
        # mission's objectives can appear *before* its Contract Accepted
        # notification line -- record_objective_marker() then defensively
        # creates a bare mission row with a blank title. When Contract
        # Accepted is processed moments later, it must fill that title in
        # rather than treating the pre-existing row as an already-known
        # restore and silently skipping it (this produced "(untitled
        # contract)" cards on the dashboard).
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00.000Z",
        )
        self.assertEqual(database.get_mission(mission_id)["display_title"], "")

        created = database.upsert_mission_accepted(
            mission_id, "Member Hauler Needed for M Shipment - Stanton Gateway -> Ruin Station",
            "Member", "M", "Stanton Gateway -> Ruin Station", "2026-01-01T00:00:00.100Z",
        )

        mission = database.get_mission(mission_id)
        self.assertTrue(created)
        self.assertEqual(mission["display_title"], "Member Hauler Needed for M Shipment - Stanton Gateway -> Ruin Station")
        self.assertEqual(mission["rank"], "Member")
        self.assertEqual(mission["source_summary"], "Stanton Gateway")


class ObjectiveKeyTests(DatabaseTestCase):
    def test_same_objective_id_under_different_missions_stays_distinct(self):
        # handoff doc section 24: the same objective family ID appeared under
        # two different Mission IDs (Example B vs Example C).
        family_id = "pickup_2a16b664-958f-4a08-8978-b5ee55aa17d4_0"
        mission_b = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_c = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        database.complete_objective(mission_b, family_id, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_c, family_id, "2026-01-01T00:05:00Z")

        objectives_b = database.get_objectives(mission_b)
        objectives_c = database.get_objectives(mission_c)

        self.assertEqual(len(objectives_b), 1)
        self.assertEqual(len(objectives_c), 1)
        self.assertEqual(objectives_b[0]["objective_id"], family_id)
        self.assertEqual(objectives_c[0]["objective_id"], family_id)


class CargoAggregationTests(DatabaseTestCase):
    def test_mission_total_scu_sums_distinct_objectives_without_double_counting(self):
        mission_id = "879becc1-9b7e-4423-90bb-ba0c602c3f6b"
        deliveries = [
            ("dropoff_a_0", "Processed Food", "Sunset Mesa", 7),
            ("dropoff_a_1", "Processed Food", "Bueno Ravine", 2),
            ("dropoff_a_2", "Processed Food", "Shepherd's Rest", 4),
            ("dropoff_a_3", "Processed Food", "Chawla's Beach", 7),
        ]
        for objective_id, cargo, destination, total in deliveries:
            database.upsert_objective(mission_id, objective_id, "Dropoff", cargo, destination, 0, total, "2026-01-01T00:00:00Z")

        # Re-sending the same progress update again (as SC does while a
        # notification is queued) must not double the total.
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Processed Food", "Sunset Mesa", 0, 7, "2026-01-01T00:00:01Z")

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["total_scu"], 20)
        self.assertEqual(mission["cargo"], "Processed Food")

    def test_resolves_cargo_type_id_for_known_commodity(self):
        # cargoTypes.json (project root) is the reference id list used for
        # future export -- not shown in the UI, just carried alongside cargo.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_objective(
            mission_id, "dropoff_a_0", "Dropoff", "Waste", "Somewhere above Pyro V", 0, 10, "2026-01-01T00:00:00Z",
        )
        objective = database.get_objectives(mission_id)[0]
        self.assertIsNotNone(objective["cargo_type_id"])

    def test_unknown_cargo_name_leaves_id_null(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_objective(
            mission_id, "dropoff_a_0", "Dropoff", "TotallyMadeUpCommodity", "Somewhere", 0, 10, "2026-01-01T00:00:00Z",
        )
        objective = database.get_objectives(mission_id)[0]
        self.assertIsNone(objective["cargo_type_id"])


class ActiveCargoLoadTests(DatabaseTestCase):
    def test_sums_pending_scu_across_active_missions(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        database.upsert_mission_accepted(mission_a, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_mission_accepted(mission_b, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_a, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 30, "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_b, "dropoff_b_0", "Dropoff", "Carbon", "Y", 0, 20, "2026-01-01T00:00:00Z")

        self.assertEqual(database.get_active_cargo_load(), 50)

    def test_completed_delivery_no_longer_counts(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 30, "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_1", "Dropoff", "Waste", "Y", 0, 15, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_active_cargo_load(), 15)

    def test_completed_and_dismissed_missions_are_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 30, "2026-01-01T00:00:00Z")
        database.complete_mission(mission_id, "2026-01-01T02:00:00Z")

        self.assertEqual(database.get_active_cargo_load(), 0)


class TerminalStatusStickyTests(DatabaseTestCase):
    def test_abandon_after_complete_does_not_overwrite_status(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(mission_id, "2026-01-01T02:00:00Z")
        database.abandon_mission(mission_id, "2026-01-01T03:00:00Z")

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["status"], "Completed")
        self.assertEqual(mission["completed_at"], "2026-01-01T02:00:00Z")

    def test_mission_ended_and_end_mission_complete_do_not_duplicate(self):
        # handoff doc section 9: both MissionEnded and EndMission[Complete]
        # can appear for the same mission -- the second must be confirmation only.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(mission_id, "2026-01-01T02:00:00Z")
        database.complete_mission(mission_id, "2026-01-01T02:00:05Z")

        self.assertEqual(len(database.get_missions()), 1)
        mission = database.get_mission(mission_id)
        self.assertEqual(mission["completed_at"], "2026-01-01T02:00:00Z")


class CrashRestartTests(DatabaseTestCase):
    def test_no_completion_event_keeps_mission_active(self):
        # handoff doc section 19: never auto-abandon a mission just because
        # the game/tracker closed without an EndMission event.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["status"], "Active")


class RewardTests(DatabaseTestCase):
    def test_set_and_clear_reward(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        database.set_reward(mission_id, 745250)
        self.assertEqual(database.get_mission(mission_id)["reward"], 745250)

        database.set_reward(mission_id, None)
        self.assertIsNone(database.get_mission(mission_id)["reward"])

    def test_set_reward_if_unset_fills_a_blank_reward(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        database.set_reward_if_unset(mission_id, 101000)

        self.assertEqual(database.get_mission(mission_id)["reward"], 101000)

    def test_set_reward_if_unset_never_overwrites_an_existing_value(self):
        # A player-entered (or previously auto-detected) reward must survive
        # a full log replay re-emitting the same "Awarded" notification.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.set_reward(mission_id, 745250)

        database.set_reward_if_unset(mission_id, 999)

        self.assertEqual(database.get_mission(mission_id)["reward"], 745250)


class ManualStatusOverrideTests(DatabaseTestCase):
    def test_manual_abandon_overrides_active_status(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        database.manual_set_status(mission_id, "Abandoned", "2026-01-02T00:00:00Z")

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["status"], "Abandoned")
        self.assertEqual(mission["completed_at"], "2026-01-02T00:00:00Z")

    def test_manual_reactivate_clears_completed_at(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(mission_id, "2026-01-01T02:00:00Z")

        database.manual_set_status(mission_id, "Active", "2026-01-02T00:00:00Z")

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["status"], "Active")
        self.assertIsNone(mission["completed_at"])


class DismissMissionTests(DatabaseTestCase):
    def test_dismissed_mission_is_hidden_from_default_queries(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        database.dismiss_mission(mission_id, "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_missions(), [])
        grouped = database.get_missions_grouped()
        self.assertEqual(sum(len(v) for v in grouped.values()), 0)
        # The row itself is preserved (handoff doc section 34: keep all
        # Mission IDs for debugging/reconciliation), just hidden by default.
        self.assertIsNotNone(database.get_mission(mission_id))

    def test_dismissed_mission_stays_dismissed_across_log_replay(self):
        # A full log replay on the next app start re-sends the original
        # Contract Accepted line -- this must not resurrect a dismissed
        # mission back onto the dashboard.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.dismiss_mission(mission_id, "2026-01-01T01:00:00Z")

        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T02:00:00Z")

        self.assertEqual(database.get_missions(), [])


class ObjectiveMarkerTests(DatabaseTestCase):
    def test_marker_creates_objective_before_completion_and_sets_mission_metadata(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        objective_id = "pickup_488a294f-7665-4c7c-8eaa-7a91d82b245f_0"
        database.record_objective_marker(
            mission_id, objective_id, "Pickup", "RedWind_Hauling", "RedWind_Pyro_Test",
            "a3b93395-78ea-4ef1-ac90-25e85566876c", 1.0, 2.0, 3.0, "771846776362", "2026-01-01T00:00:00Z",
        )

        objectives = database.get_objectives(mission_id)
        self.assertEqual(len(objectives), 1)
        self.assertEqual(objectives[0]["status"], "Active")
        self.assertEqual(objectives[0]["position_x"], 1.0)

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["generator"], "RedWind_Hauling")
        self.assertEqual(mission["internal_contract"], "RedWind_Pyro_Test")
        self.assertEqual(mission["contract_definition_id"], "a3b93395-78ea-4ef1-ac90-25e85566876c")

    def test_marker_after_completion_does_not_revert_status(self):
        # Markers and ObjectiveUpserted completions can arrive in either order
        # across a full log replay -- a marker must never undo a completion.
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        objective_id = "pickup_488a294f-7665-4c7c-8eaa-7a91d82b245f_0"
        database.complete_objective(mission_id, objective_id, "2026-01-01T00:00:00Z")

        database.record_objective_marker(
            mission_id, objective_id, "Pickup", "RedWind_Hauling", "RedWind_Pyro_Test",
            "a3b93395-78ea-4ef1-ac90-25e85566876c", 1.0, 2.0, 3.0, "771846776362", "2026-01-01T00:05:00Z",
        )

        objective = database.get_objectives(mission_id)[0]
        self.assertEqual(objective["status"], "Completed")


class ContainerSizeTests(DatabaseTestCase):
    def test_set_and_clear_container_size(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        database.set_container_size(mission_id, 8)
        self.assertEqual(database.get_mission(mission_id)["container_size"], 8)

        database.set_container_size(mission_id, None)
        self.assertIsNone(database.get_mission(mission_id)["container_size"])


class PickupLocationTests(DatabaseTestCase):
    def test_set_and_clear_pickup_location(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )

        database.set_objective_location(mission_id, "pickup_x_0", "Stanton Gateway")
        objective = database.get_objectives(mission_id)[0]
        self.assertEqual(objective["destination"], "Stanton Gateway")

        database.set_objective_location(mission_id, "pickup_x_0", None)
        self.assertIsNone(database.get_objectives(mission_id)[0]["destination"])

    def test_does_not_touch_log_derived_dropoff_destination(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_objective(
            mission_id, "dropoff_a_0", "Dropoff", "Waste", "Rod's Fuel above Pyro V", 0, 10, "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_never_created", "Somewhere")

        objective = database.get_objectives(mission_id)[0]
        self.assertEqual(objective["destination"], "Rod's Fuel above Pyro V")

    def test_manually_filling_in_cargo_and_scu_updates_mission_totals(self):
        # Some real Pyro contracts never get a "New Objective: Deliver" line
        # for one of their dropoffs at all (confirmed against real log
        # backups) -- the player has to enter cargo/SCU manually, and that
        # must feed into the mission's total_scu/cargo like any other dropoff.
        mission_id = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        database.record_objective_marker(
            mission_id, "dropoff_2a16b664-958f-4a08-8978-b5ee55aa17d4_0", "Dropoff", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )

        database.set_objective_location(mission_id, "dropoff_2a16b664-958f-4a08-8978-b5ee55aa17d4_0", "Endgame", "Waste", 61)

        objective = database.get_objectives(mission_id)[0]
        self.assertEqual(objective["destination"], "Endgame")
        self.assertEqual(objective["cargo"], "Waste")
        self.assertEqual(objective["total_scu"], 61)
        self.assertIsNotNone(objective["cargo_type_id"])

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["total_scu"], 61)
        self.assertEqual(mission["cargo"], "Waste")

    def test_location_only_edit_does_not_clear_existing_cargo_scu(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_objective(
            mission_id, "dropoff_a_0", "Dropoff", "Waste", "Old Name", 0, 61, "2026-01-01T00:00:00Z",
        )

        database.set_objective_location(mission_id, "dropoff_a_0", "Endgame", "Waste", None)

        objective = database.get_objectives(mission_id)[0]
        self.assertEqual(objective["destination"], "Endgame")
        self.assertEqual(objective["total_scu"], 61)


class PickupSkippedTests(DatabaseTestCase):
    def test_set_and_clear_skipped(self):
        # Some Pyro contracts are bugged so every pickup's cargo actually
        # lands at the last pickup in the list -- the player needs to mark
        # the earlier, dead pickup entries as skipped rather than locate them.
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )

        database.set_objective_skipped(mission_id, "pickup_x_0", True)
        self.assertEqual(database.get_objectives(mission_id)[0]["skipped"], 1)

        database.set_objective_skipped(mission_id, "pickup_x_0", False)
        self.assertEqual(database.get_objectives(mission_id)[0]["skipped"], 0)


class KnownLocationsTests(DatabaseTestCase):
    def test_collects_dropoff_destinations_and_title_names(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(
            mission_id, "Member Hauler Needed for M Shipment - Ruin Station -> Rod's Fuel 'N Supplies",
            "Member", "M", "Ruin Station -> Rod's Fuel 'N Supplies", "2026-01-01T00:00:00Z",
        )
        database.upsert_objective(
            mission_id, "dropoff_a_0", "Dropoff", "Waste", "Rod's Fuel above Pyro V", 0, 10, "2026-01-01T00:00:00Z",
        )

        locations = database.get_known_locations()
        self.assertIn("Ruin Station", locations)
        self.assertIn("Rod's Fuel 'N Supplies", locations)
        self.assertIn("Rod's Fuel above Pyro V", locations)

    def test_manually_set_objective_location_joins_known_locations(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_x_0", "Some New Outpost")

        self.assertIn("Some New Outpost", database.get_known_locations())

    def test_no_duplicates_and_sorted(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(
            mission_id, "Member Hauler Needed for M Shipment - Ruin Station -> X",
            "Member", "M", "Ruin Station -> X", "2026-01-01T00:00:00Z",
        )
        database.upsert_objective(
            mission_id, "dropoff_a_0", "Dropoff", "Waste", "Ruin Station", 0, 10, "2026-01-01T00:00:00Z",
        )

        locations = database.get_known_locations()
        self.assertEqual(locations.count("Ruin Station"), 1)
        self.assertEqual(locations, sorted(locations))

    def test_includes_reference_locations_not_seen_in_log(self):
        # options.json (project root) covers every named Star Citizen
        # location, not just ones this player has already visited -- a
        # location that has never appeared in Game.log should still be
        # offered in the picker.
        locations = database.get_known_locations()
        self.assertIn("Baijini Point", locations)


class GetStatsTests(DatabaseTestCase):
    def test_reward_total_only_counts_completed_missions(self):
        # A reward manually entered on an Active/Abandoned/Failed mission is
        # still real data worth keeping on that mission's card, but must
        # never count toward the "earnings" stat -- only completed
        # contracts represent money actually banked for hauling work done.
        completed_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        abandoned_id = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        active_id = "62352029-d73c-41df-8343-46ac5df4f7bf"

        database.upsert_mission_accepted(completed_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(completed_id, "2026-01-01T01:00:00Z")
        database.set_reward(completed_id, 100000)

        database.upsert_mission_accepted(abandoned_id, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.abandon_mission(abandoned_id, "2026-01-01T01:00:00Z")
        database.set_reward(abandoned_id, 50000)

        database.upsert_mission_accepted(active_id, "C", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.set_reward(active_id, 25000)

        stats = database.get_stats()

        self.assertEqual(stats["reward_total"], 100000)

    def test_average_reward_per_scu_only_uses_completed_reward_and_scu(self):
        completed_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        abandoned_id = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        database.upsert_mission_accepted(completed_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(completed_id, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 100, "2026-01-01T00:00:00Z")
        database.complete_mission(completed_id, "2026-01-01T01:00:00Z")
        database.set_reward(completed_id, 100000)

        database.upsert_mission_accepted(abandoned_id, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(abandoned_id, "dropoff_b_0", "Dropoff", "Waste", "X", 0, 500, "2026-01-01T00:00:00Z")
        database.abandon_mission(abandoned_id, "2026-01-01T01:00:00Z")
        database.set_reward(abandoned_id, 999999)

        stats = database.get_stats()

        self.assertEqual(stats["average_reward_per_scu"], 1000.0)

    def test_active_reward_total_only_counts_active_missions(self):
        active_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        completed_id = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        abandoned_id = "62352029-d73c-41df-8343-46ac5df4f7bf"

        database.upsert_mission_accepted(active_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.set_reward(active_id, 500000)

        database.upsert_mission_accepted(completed_id, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(completed_id, "2026-01-01T01:00:00Z")
        database.set_reward(completed_id, 100000)

        database.upsert_mission_accepted(abandoned_id, "C", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.abandon_mission(abandoned_id, "2026-01-01T01:00:00Z")
        database.set_reward(abandoned_id, 999999)

        stats = database.get_stats()

        self.assertEqual(stats["active_reward_total"], 500000)


if __name__ == "__main__":
    unittest.main()
