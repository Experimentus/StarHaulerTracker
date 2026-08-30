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


class SplitRouteCleansLocationNamesTests(DatabaseTestCase):
    def test_strips_the_games_positional_suffix_from_each_side(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(
            mission_id, "title",
            "Member", "M", "Checkmate at the L4 Lagrange of Pyro II -> Ruin Station above Pyro VI",
            "2026-01-01T00:00:00.000Z",
        )

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["source_summary"], "Checkmate")
        self.assertEqual(mission["destination_summary"], "Ruin Station")

    def test_multiple_comma_separated_destinations_are_each_cleaned_not_collapsed(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(
            mission_id, "title", "Member", "M",
            "Ruin Station -> Megumi Refueling at the L5 Lagrange of Pyro VI, "
            "Starlight Service Station at the L1 Lagrange of Pyro III",
            "2026-01-01T00:00:00.000Z",
        )

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["destination_summary"], "Megumi Refueling, Starlight Service Station")


class BackfillCleanLocationNamesTests(DatabaseTestCase):
    def test_reinitializing_the_db_cleans_up_previously_stored_junk_destinations(self):
        # Simulates data written before clean_location_name() existed --
        # raw SQL, bypassing the (already-cleaning) normal write path.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "title", "Member", "M", None, "2026-01-01T00:00:00.000Z")
        conn = database._conn
        conn.execute(
            "INSERT INTO objectives (mission_id, objective_id, objective_type, cargo, destination, current_scu, total_scu, status) "
            "VALUES (?, 'dropoff_0', 'Dropoff', 'Waste', 'Ruin Station above Pyro VI', 0, 10, 'Active')",
            (mission_id,),
        )
        conn.execute(
            "UPDATE missions SET source_summary = ?, destination_summary = ? WHERE mission_id = ?",
            ("Checkmate at the L4 Lagrange of Pyro II", "Ruin Station above Pyro VI", mission_id),
        )
        conn.commit()
        database.close_db()

        database.init_db(self.db_path)

        objectives = database.get_active_travel_locations()
        self.assertEqual(objectives["deliveries"][0]["location"], "Ruin Station")
        mission = database.get_mission(mission_id)
        self.assertEqual(mission["source_summary"], "Checkmate")
        self.assertEqual(mission["destination_summary"], "Ruin Station")

    def test_is_a_no_op_when_names_are_already_clean(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(
            mission_id, "title", "Member", "M", "Checkmate -> Ruin Station", "2026-01-01T00:00:00.000Z"
        )
        database.close_db()

        database.init_db(self.db_path)

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["source_summary"], "Checkmate")
        self.assertEqual(mission["destination_summary"], "Ruin Station")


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
        # cargoTypes.json is the reference id list used for future export --
        # not shown in the UI, just carried alongside cargo.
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

    def test_manual_cargo_and_scu_on_a_pickup_is_never_double_counted(self):
        # A pickup and its matching dropoff naturally share the same cargo
        # name -- manually noting "Tungsten, 50 SCU" on the pickup must not
        # add another 50 on top of the dropoff's own 50 when they're grouped
        # by cargo name.
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Tungsten", "Teasa Spaceport", 0, 50, "2026-01-01T00:00:00Z")

        database.set_objective_location(mission_id, "pickup_x_0", "Everus Harbor", "Tungsten", 50)

        pickup = next(o for o in database.get_objectives(mission_id) if o["objective_id"] == "pickup_x_0")
        self.assertEqual(pickup["cargo"], "Tungsten")
        self.assertEqual(pickup["total_scu"], 50)

        mission = database.get_mission(mission_id)
        self.assertEqual(mission["total_scu"], 50)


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
        # starSystems.json covers every curated location in the systems the
        # player has added, not just ones already visited --
        # a location that has never appeared in Game.log should still be
        # offered in the picker. This test's DB is empty, so any match can
        # only have come from that reference file, not from mission data.
        locations = database.get_known_locations()
        self.assertIn("Ruin Station", locations)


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


class EarningsByDayTests(DatabaseTestCase):
    def test_groups_completed_missions_by_day_and_sums_scu_and_reward(self):
        same_day_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        same_day_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        other_day = "62352029-d73c-41df-8343-46ac5df4f7bf"

        database.upsert_mission_accepted(same_day_a, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(same_day_a, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 50, "2026-01-01T00:00:00Z")
        database.complete_mission(same_day_a, "2026-01-05T10:00:00.000Z")
        database.set_reward(same_day_a, 100000)

        database.upsert_mission_accepted(same_day_b, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(same_day_b, "dropoff_b_0", "Dropoff", "Waste", "X", 0, 50, "2026-01-01T00:00:00Z")
        database.complete_mission(same_day_b, "2026-01-05T18:00:00.000Z")
        database.set_reward(same_day_b, 100000)

        database.upsert_mission_accepted(other_day, "C", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(other_day, "dropoff_c_0", "Dropoff", "Waste", "X", 0, 30, "2026-01-01T00:00:00Z")
        database.complete_mission(other_day, "2026-01-06T10:00:00.000Z")
        database.set_reward(other_day, 999999)

        days = {d["day"]: d for d in database.get_earnings_by_day()}

        self.assertEqual(days["2026-01-05"]["contracts_completed"], 2)
        self.assertEqual(days["2026-01-05"]["scu_delivered"], 100)
        self.assertEqual(days["2026-01-05"]["reward_total"], 200000)
        self.assertEqual(days["2026-01-06"]["contracts_completed"], 1)

    def test_active_abandoned_and_dismissed_missions_are_excluded(self):
        active_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        abandoned_id = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        dismissed_id = "62352029-d73c-41df-8343-46ac5df4f7bf"

        database.upsert_mission_accepted(active_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

        database.upsert_mission_accepted(abandoned_id, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.abandon_mission(abandoned_id, "2026-01-05T00:00:00.000Z")

        database.upsert_mission_accepted(dismissed_id, "C", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(dismissed_id, "2026-01-05T00:00:00.000Z")
        database.dismiss_mission(dismissed_id, "2026-01-05T00:00:00.000Z")

        self.assertEqual(database.get_earnings_by_day(), [])

    def test_missions_without_reward_still_count_toward_contracts_and_scu_but_not_reward_total(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 50, "2026-01-01T00:00:00Z")
        database.complete_mission(mission_id, "2026-01-05T00:00:00.000Z")

        day = database.get_earnings_by_day()[0]

        self.assertEqual(day["contracts_completed"], 1)
        self.assertEqual(day["scu_delivered"], 50)
        self.assertEqual(day["reward_total"], 0)
        self.assertIsNone(day["auec_per_scu"])

    def test_auec_per_scu_only_uses_reward_bearing_scu(self):
        rewarded_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        unrewarded_id = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        database.upsert_mission_accepted(rewarded_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(rewarded_id, "dropoff_a_0", "Dropoff", "Waste", "X", 0, 100, "2026-01-01T00:00:00Z")
        database.complete_mission(rewarded_id, "2026-01-05T00:00:00.000Z")
        database.set_reward(rewarded_id, 100000)

        database.upsert_mission_accepted(unrewarded_id, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(unrewarded_id, "dropoff_b_0", "Dropoff", "Waste", "X", 0, 400, "2026-01-01T00:00:00Z")
        database.complete_mission(unrewarded_id, "2026-01-05T12:00:00.000Z")

        day = database.get_earnings_by_day()[0]

        self.assertEqual(day["auec_per_scu"], 1000.0)

    def test_missing_completed_at_is_excluded_from_grouping(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        # Force status to Completed without a completed_at timestamp -- an
        # edge case that must never crash the day-slicing logic.
        database.complete_mission(mission_id, "2026-01-05T00:00:00.000Z")
        with database._lock:
            database._conn.execute(
                "UPDATE missions SET completed_at = NULL WHERE mission_id = ?", (mission_id,)
            )
            database._conn.commit()

        self.assertEqual(database.get_earnings_by_day(), [])

    def test_result_sorted_by_day_descending(self):
        earlier = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        later = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        database.upsert_mission_accepted(earlier, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(earlier, "2026-01-01T00:00:00.000Z")

        database.upsert_mission_accepted(later, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.complete_mission(later, "2026-01-10T00:00:00.000Z")

        days = database.get_earnings_by_day()

        self.assertEqual([d["day"] for d in days], ["2026-01-10", "2026-01-01"])


class LocationScuStatsTests(DatabaseTestCase):
    def test_delivered_scu_sums_completed_nonskipped_dropoffs_by_destination(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        database.upsert_mission_accepted(mission_a, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_a, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 40, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_a, "dropoff_a_0", "2026-01-01T01:00:00Z")

        database.upsert_mission_accepted(mission_b, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_b, "dropoff_b_0", "Dropoff", "Waste", "Endgame", 0, 60, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_b, "dropoff_b_0", "2026-01-01T01:00:00Z")

        locations = {l["location"]: l for l in database.get_location_scu_stats()}

        self.assertEqual(locations["Endgame"]["delivered_scu"], 100)

    def test_skipped_dropoff_excluded_from_delivered_scu(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 40, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")
        database.set_objective_skipped(mission_id, "dropoff_a_0", True)

        locations = database.get_location_scu_stats()

        self.assertEqual(locations, [])

    def test_incomplete_dropoff_excluded_from_delivered_scu(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 40, "2026-01-01T00:00:00Z")

        locations = database.get_location_scu_stats()

        self.assertEqual(locations, [])

    def test_dismissed_mission_excluded_from_delivered_scu(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 40, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")
        database.dismiss_mission(mission_id, "2026-01-01T02:00:00Z")

        locations = database.get_location_scu_stats()

        self.assertEqual(locations, [])

    def test_delivered_scu_counts_even_if_mission_itself_still_active(self):
        # One leg of a multi-leg contract can already be delivered while the
        # rest of the mission is still Active -- that cargo really did land
        # there, so it must count even though mission.status != Completed.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 40, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_mission(mission_id)["status"], "Active")

        locations = {l["location"]: l for l in database.get_location_scu_stats()}

        self.assertEqual(locations["Endgame"]["delivered_scu"], 40)

    def test_single_pickup_mission_credits_dropoff_scu_to_that_pickup_location(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_x_0", "Stanton Gateway")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 75, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        locations = {l["location"]: l for l in database.get_location_scu_stats()}

        self.assertEqual(locations["Stanton Gateway"]["picked_up_scu"], 75)
        self.assertEqual(locations["Stanton Gateway"]["delivered_scu"], 0)

    def test_mission_with_two_pickups_excluded_from_picked_up_scu(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_x_0", "Stanton Gateway")
        database.record_objective_marker(
            mission_id, "pickup_x_1", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_x_1", "Everus Harbor")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 75, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        locations = {l["location"]: l for l in database.get_location_scu_stats()}

        # Neither pickup location has any dropoff of its own and neither
        # gets picked_up_scu credit (2 effective pickups excludes both) --
        # a location with no data at all gets no row rather than a
        # fabricated all-zero one.
        self.assertNotIn("Stanton Gateway", locations)
        self.assertNotIn("Everus Harbor", locations)

    def test_mission_with_zero_pickups_excluded_from_picked_up_scu(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 75, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        locations = database.get_location_scu_stats()

        self.assertEqual(sum(l["picked_up_scu"] for l in locations), 0)

    def test_pickup_without_location_set_excluded_from_picked_up_scu(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 75, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        locations = database.get_location_scu_stats()

        self.assertEqual(sum(l["picked_up_scu"] for l in locations), 0)

    def test_skipped_pickup_not_counted_toward_effective_pickup_count(self):
        # The documented bugged-Pyro case: multiple pickup entries where only
        # one is real, the rest marked skipped by the player. The skipped
        # ones must not count as extra pickups -- the mission still has
        # exactly one *effective* pickup and its dropoff SCU is credited to it.
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        database.upsert_mission_accepted(mission_id, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.record_objective_marker(
            mission_id, "pickup_x_0", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_x_0", "Stanton Gateway")
        database.set_objective_skipped(mission_id, "pickup_x_0", True)
        database.record_objective_marker(
            mission_id, "pickup_x_1", "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        database.set_objective_location(mission_id, "pickup_x_1", "Everus Harbor")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 75, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        locations = {l["location"]: l for l in database.get_location_scu_stats()}

        self.assertEqual(locations["Everus Harbor"]["picked_up_scu"], 75)
        # The skipped pickup's location has no dropoff of its own and gets
        # no picked_up_scu credit -- no row at all, not a fabricated zero.
        self.assertNotIn("Stanton Gateway", locations)

    def test_result_sorted_alphabetically_by_location(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        database.upsert_mission_accepted(mission_a, "A", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_a, "dropoff_a_0", "Dropoff", "Waste", "Zeta Station", 0, 10, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_a, "dropoff_a_0", "2026-01-01T01:00:00Z")

        database.upsert_mission_accepted(mission_b, "B", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_b, "dropoff_b_0", "Dropoff", "Waste", "Alpha Station", 0, 10, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_b, "dropoff_b_0", "2026-01-01T01:00:00Z")

        locations = database.get_location_scu_stats()

        self.assertEqual([l["location"] for l in locations], ["Alpha Station", "Zeta Station"])


class CargoManifestTests(DatabaseTestCase):
    def _accept_with_dropoff(self, mission_id, total_scu, container_size, destination="Endgame", cargo="Waste"):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", cargo, destination, 0, total_scu, "2026-01-01T00:00:00Z")
        if container_size is not None:
            database.set_container_size(mission_id, container_size)

    def test_splits_total_scu_into_full_boxes_plus_remainder(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 20, 8)

        boxes = database.get_cargo_manifest()

        self.assertEqual([b["box_scu"] for b in boxes], [8, 8, 4])
        self.assertEqual([b["box_index"] for b in boxes], [0, 1, 2])

    def test_remainder_that_is_not_a_standard_size_is_decomposed_into_real_boxes(self):
        # 83 SCU / 8 SCU container = 10 full boxes + 3 left over. There is
        # no such thing as a 3-SCU container in-game, so the remainder must
        # become real standard sizes that sum to it (2 + 1), never a
        # fabricated "3 SCU box".
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 83, 8)

        boxes = database.get_cargo_manifest()

        self.assertEqual([b["box_scu"] for b in boxes], [8] * 10 + [2, 1])
        self.assertEqual(sum(b["box_scu"] for b in boxes), 83)

    def test_evenly_divisible_total_has_no_remainder_box(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 16, 8)

        boxes = database.get_cargo_manifest()

        self.assertEqual([b["box_scu"] for b in boxes], [8, 8])

    def test_dropoff_without_container_size_is_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 20, None)

        self.assertEqual(database.get_cargo_manifest(), [])

    def test_completed_dropoff_is_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 20, 8)
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_manifest(), [])

    def test_abandoned_mission_is_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 20, 8)
        database.abandon_mission(mission_id, "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_manifest(), [])

    def test_dismissed_mission_is_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 20, 8)
        database.dismiss_mission(mission_id, "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_manifest(), [])


class CargoPlacementTests(DatabaseTestCase):
    SHIP_ID = 104  # Ironclad Assault -- real ship, zones Starboard/Port (A-T x A-F/H-M, height 6)

    def _accept_with_dropoff(self, mission_id, total_scu, container_size, destination="Endgame", cargo="Waste"):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", cargo, destination, 0, total_scu, "2026-01-01T00:00:00Z")
        database.set_container_size(mission_id, container_size)

    def test_places_a_box_successfully(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)

        result = database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        self.assertTrue(result.get("ok"))
        self.assertEqual(result["height_pos"], 0)
        placements = database.get_cargo_placements(self.SHIP_ID)
        self.assertEqual(len(placements), 1)

    def test_rejects_a_box_whose_footprint_overlaps_another_box_at_a_non_anchor_cell(self):
        # An 8-SCU box is a 2x2 footprint. One anchored at A/A covers
        # A/A, A/B, B/A, B/B. A second box anchored at A/B (not A/B's own
        # anchor, but overlapping the first box's far side) must be
        # rejected at the same height -- even though A/B was never itself
        # used as an anchor, it's still covered by the first box.
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        self._accept_with_dropoff(mission_a, 8, 8)
        self._accept_with_dropoff(mission_b, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_a, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        result = database.place_cargo_box(self.SHIP_ID, mission_b, "dropoff_a_0", 0, 8, "Starboard", "A", "B", height_pos=0)

        self.assertIn("error", result)

    def test_rejects_unknown_zone(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)

        result = database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Nonexistent", "A", "A")

        self.assertIn("error", result)
        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_rejects_position_outside_zone_bounds(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)

        # Starboard zone width is A-F -- Z is far outside it.
        result = database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "Z")

        self.assertIn("error", result)

    def test_rejects_footprint_overflowing_zone_edge(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)

        # Starboard width is A-F (6 wide); an 8-SCU box is 2x2x2 -- anchored
        # at the last column F, its 2-wide footprint would spill past F.
        result = database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "F")

        self.assertIn("error", result)

    def test_second_box_at_same_footprint_stacks_on_top(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 16, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        result = database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 1, 8, "Starboard", "A", "A")

        self.assertTrue(result.get("ok"))
        self.assertEqual(result["height_pos"], 2)  # stacked directly on the first 8-SCU (2-layer-tall) box

    def test_rejects_stack_exceeding_zone_height(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 32, 32)
        # A 32-SCU box is 8x2x2 -- three of them stacked is 6 layers (fits
        # the zone's height exactly), a fourth must not fit.
        for i in range(3):
            database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", i, 32, "Starboard", "A", "A")

        result = database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 3, 32, "Starboard", "A", "A")

        self.assertIn("error", result)

    def test_re_placing_the_same_box_updates_rather_than_duplicates(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "C", "A")

        placements = database.get_cargo_placements(self.SHIP_ID)
        self.assertEqual(len(placements), 1)
        self.assertEqual(placements[0]["length_pos"], "C")

    def test_remove_cargo_placement(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.remove_cargo_placement(self.SHIP_ID, mission_id, "dropoff_a_0", 0)

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_completing_the_objective_clears_its_placements(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_dismissing_the_mission_clears_its_placements(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.dismiss_mission(mission_id, "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_auto_arrange_packs_the_full_manifest_without_error(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        self._accept_with_dropoff(mission_a, 40, 8, destination="Endgame")
        self._accept_with_dropoff(mission_b, 24, 8, destination="Stanton Gateway")

        result = database.auto_arrange_cargo(self.SHIP_ID)

        self.assertEqual(result["unplaced_count"], 0)
        self.assertEqual(len(result["placed"]), 8)  # (40+24)/8 = 8 boxes total
        placements = database.get_cargo_placements(self.SHIP_ID)
        self.assertEqual(len(placements), 8)

    def test_auto_arrange_clears_previous_placements_first(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "T", "F")

        database.auto_arrange_cargo(self.SHIP_ID)

        placements = database.get_cargo_placements(self.SHIP_ID)
        self.assertEqual(len(placements), 1)
        self.assertNotEqual((placements[0]["length_pos"], placements[0]["width_pos"]), ("T", "F"))


class CargoPlacementCleanupTests(DatabaseTestCase):
    # A stale placement is worse than an empty grid -- it looks like real,
    # already-stowed cargo when it no longer corresponds to anything.
    SHIP_ID = 104  # Ironclad Assault -- real ship, zones Starboard/Port

    def _accept_with_dropoff(self, mission_id, total_scu, container_size, destination="Endgame", cargo="Waste"):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", cargo, destination, 0, total_scu, "2026-01-01T00:00:00Z")
        database.set_container_size(mission_id, container_size)

    def test_abandoning_a_mission_clears_its_placed_boxes(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.abandon_mission(mission_id, "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_failing_a_mission_clears_its_placed_boxes(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.fail_mission(mission_id, "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_manually_setting_status_away_from_active_clears_placed_boxes(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.manual_set_status(mission_id, "Abandoned", "2026-01-01T01:00:00Z")

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_manually_reactivating_a_mission_does_not_touch_placements(self):
        # Only leaving Active is a cleanup trigger -- re-activating an
        # already-terminal mission has nothing stale to clear.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.manual_set_status(mission_id, "Active", "2026-01-01T01:00:00Z")

        self.assertEqual(len(database.get_cargo_placements(self.SHIP_ID)), 1)

    def test_changing_container_size_clears_existing_placements_for_that_mission(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.set_container_size(mission_id, 4)

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])

    def test_changing_total_scu_clears_existing_placements_for_that_objective_only(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        self._accept_with_dropoff(mission_a, 8, 8)
        self._accept_with_dropoff(mission_b, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_a, "dropoff_a_0", 0, 8, "Starboard", "A", "A")
        database.place_cargo_box(self.SHIP_ID, mission_b, "dropoff_a_0", 0, 8, "Starboard", "C", "A")

        database.set_objective_location(mission_a, "dropoff_a_0", "Endgame", total_scu=16)

        placements = database.get_cargo_placements(self.SHIP_ID)
        self.assertEqual(len(placements), 1)
        self.assertEqual(placements[0]["mission_id"], mission_b)

    def test_editing_location_without_changing_total_scu_leaves_placements_alone(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")

        database.set_objective_location(mission_id, "dropoff_a_0", "Checkmate")

        self.assertEqual(len(database.get_cargo_placements(self.SHIP_ID)), 1)

    def test_clear_all_removes_every_placement_for_this_ship_only(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 8, 8)
        database.place_cargo_box(self.SHIP_ID, mission_id, "dropoff_a_0", 0, 8, "Starboard", "A", "A")
        other_ship_id = 35  # a different real ship with its own cargo grid (zone "Front", B-G wide)
        database.place_cargo_box(other_ship_id, mission_id, "dropoff_a_0", 0, 8, "Front", "B", "B")

        database.clear_cargo_placements(self.SHIP_ID)

        self.assertEqual(database.get_cargo_placements(self.SHIP_ID), [])
        self.assertEqual(len(database.get_cargo_placements(other_ship_id)), 1)


class AutoArrangeContractSpacingTests(DatabaseTestCase):
    SHIP_ID = 104  # Ironclad Assault -- real ship, zones Starboard/Port (A-T x A-F/H-M, height 6)

    def _accept_with_dropoff(self, mission_id, total_scu, container_size, destination="Endgame", cargo="Waste"):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", cargo, destination, 0, total_scu, "2026-01-01T00:00:00Z")
        database.set_container_size(mission_id, container_size)

    def test_two_contracts_boxes_never_land_edge_to_edge(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        # Six 1-SCU boxes per contract -- small enough that pure floor-space
        # packing would otherwise pack them wall-to-wall with no gap.
        self._accept_with_dropoff(mission_a, 6, 1, destination="Endgame")
        self._accept_with_dropoff(mission_b, 6, 1, destination="Checkmate")

        database.auto_arrange_cargo(self.SHIP_ID)

        placements = database.get_cargo_placements(self.SHIP_ID)
        by_mission = {}
        for p in placements:
            by_mission.setdefault(p["mission_id"], set()).add((p["zone_name"], p["length_pos"], p["width_pos"]))

        def neighbors(zone_name, length_pos, width_pos):
            for dl, dw in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                yield (zone_name, chr(ord(length_pos) + dl), chr(ord(width_pos) + dw))

        for zone_name, length_pos, width_pos in by_mission[mission_a]:
            for neighbor in neighbors(zone_name, length_pos, width_pos):
                self.assertNotIn(neighbor, by_mission[mission_b])

    def test_a_contracts_own_boxes_can_still_be_adjacent(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept_with_dropoff(mission_id, 6, 1)

        result = database.auto_arrange_cargo(self.SHIP_ID)

        self.assertEqual(result["unplaced_count"], 0)


class AutoArrangeContractClusteringTests(DatabaseTestCase):
    # Scattering one contract's cargo across zones for no reason -- when a
    # single zone would've held all of it -- is exactly the messy layout
    # reported against the old box-by-box interleaved packer.
    SHIP_ID = 104  # Ironclad Assault -- real ship, zones Starboard/Port (A-T x A-F/H-M, height 6)

    def _accept_with_dropoff(self, mission_id, total_scu, container_size, destination="Endgame", cargo="Waste"):
        database.upsert_mission_accepted(mission_id, "Title", "Member", "M", "A -> B", "2026-01-01T00:00:00Z")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", cargo, destination, 0, total_scu, "2026-01-01T00:00:00Z")
        database.set_container_size(mission_id, container_size)

    def _zones_used(self, mission_id, placements):
        return {p["zone_name"] for p in placements if p["mission_id"] == mission_id}

    def test_a_contract_that_fits_in_one_zone_is_never_split_across_zones(self):
        mission_a = "11111111-1111-1111-1111-111111111111"
        mission_b = "22222222-2222-2222-2222-222222222222"
        mission_c = "33333333-3333-3333-3333-333333333333"
        self._accept_with_dropoff(mission_a, 80, 8, destination="Endgame")
        self._accept_with_dropoff(mission_b, 64, 8, destination="Checkmate")
        self._accept_with_dropoff(mission_c, 48, 8, destination="Orbituary")

        result = database.auto_arrange_cargo(self.SHIP_ID)

        self.assertEqual(result["unplaced_count"], 0)
        placements = database.get_cargo_placements(self.SHIP_ID)
        for mission_id in (mission_a, mission_b, mission_c):
            self.assertEqual(len(self._zones_used(mission_id, placements)), 1)

    def test_only_a_contract_too_big_for_any_single_zone_spans_zones(self):
        # Regression fixture, verified against this exact packer: three
        # 320-SCU contracts (40 boxes of 8 SCU each) exceed a single zone's
        # combined capacity once the first two have claimed one zone each --
        # the third can only be placed by using both.
        mission_a = "11111111-1111-1111-1111-111111111111"
        mission_b = "22222222-2222-2222-2222-222222222222"
        mission_c = "33333333-3333-3333-3333-333333333333"
        self._accept_with_dropoff(mission_a, 320, 8, destination="Endgame")
        self._accept_with_dropoff(mission_b, 320, 8, destination="Checkmate")
        self._accept_with_dropoff(mission_c, 320, 8, destination="Orbituary")

        result = database.auto_arrange_cargo(self.SHIP_ID)

        self.assertEqual(result["unplaced_count"], 0)
        placements = database.get_cargo_placements(self.SHIP_ID)
        self.assertEqual(len(self._zones_used(mission_a, placements)), 1)
        self.assertEqual(len(self._zones_used(mission_b, placements)), 1)
        self.assertEqual(self._zones_used(mission_c, placements), {"Starboard", "Port"})


class ActiveTravelLocationsTests(DatabaseTestCase):
    def _accept(self, mission_id, title="Contract"):
        database.upsert_mission_accepted(mission_id, title, "Member", "M", "A -> B", "2026-01-01T00:00:00Z")

    def _add_pickup(self, mission_id, objective_id, destination=None, skipped=False):
        database.record_objective_marker(
            mission_id, objective_id, "Pickup", "RedWind_Hauling", "internal",
            "def-id", 0.0, 0.0, 0.0, "zone", "2026-01-01T00:00:00Z",
        )
        if destination:
            database.set_objective_location(mission_id, objective_id, destination)
        if skipped:
            database.set_objective_skipped(mission_id, objective_id, True)

    def test_groups_pending_stops_by_location_across_missions(self):
        mission_a = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_b = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"
        self._accept(mission_a, "Contract A")
        self._add_pickup(mission_a, "pickup_x_0", "Everus Harbor")
        self._accept(mission_b, "Contract B")
        self._add_pickup(mission_b, "pickup_x_0", "Everus Harbor")

        locations = database.get_active_travel_locations()

        self.assertEqual(len(locations["pickups"]), 1)
        self.assertEqual(locations["pickups"][0]["location"], "Everus Harbor")
        self.assertEqual(len(locations["pickups"][0]["stops"]), 2)
        titles = {s["display_title"] for s in locations["pickups"][0]["stops"]}
        self.assertEqual(titles, {"Contract A", "Contract B"})

    def test_only_active_missions_are_included(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept(mission_id)
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 10, "2026-01-01T00:00:00Z")
        database.complete_mission(mission_id, "2026-01-01T01:00:00Z")

        locations = database.get_active_travel_locations()

        self.assertEqual(locations["deliveries"], [])

    def test_completed_objective_on_an_otherwise_active_mission_is_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept(mission_id)
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 10, "2026-01-01T00:00:00Z")
        database.complete_objective(mission_id, "dropoff_a_0", "2026-01-01T01:00:00Z")

        locations = database.get_active_travel_locations()

        self.assertEqual(locations["deliveries"], [])

    def test_skipped_objective_is_excluded(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        self._accept(mission_id)
        self._add_pickup(mission_id, "pickup_x_0", "Everus Harbor", skipped=True)

        locations = database.get_active_travel_locations()

        self.assertEqual(locations["pickups"], [])

    def test_pickup_without_location_set_is_excluded(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        self._accept(mission_id)
        self._add_pickup(mission_id, "pickup_x_0")

        locations = database.get_active_travel_locations()

        self.assertEqual(locations["pickups"], [])

    def test_dismissed_mission_is_excluded(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept(mission_id)
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 10, "2026-01-01T00:00:00Z")
        database.dismiss_mission(mission_id, "2026-01-01T01:00:00Z")

        locations = database.get_active_travel_locations()

        self.assertEqual(locations["pickups"], [])
        self.assertEqual(locations["deliveries"], [])

    def test_delivery_stop_includes_cargo_and_scu(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        self._accept(mission_id, "Contract A")
        database.upsert_objective(mission_id, "dropoff_a_0", "Dropoff", "Waste", "Endgame", 0, 40, "2026-01-01T00:00:00Z")

        locations = database.get_active_travel_locations()

        stop = locations["deliveries"][0]["stops"][0]
        self.assertEqual(stop["cargo"], "Waste")
        self.assertEqual(stop["total_scu"], 40)


if __name__ == "__main__":
    unittest.main()
