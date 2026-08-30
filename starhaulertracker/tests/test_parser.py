import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import parser as sc_parser  # noqa: E402


def contract_accepted_line(title, mission_id):
    return (
        f'[Notice] <SHUDEvent_OnNotification> Added notification "Contract Accepted:  {title}: " '
        f'[12345] SomeQueueMetadata MissionId: [{mission_id}]'
    )


def new_objective_line(current, total, cargo, destination, mission_id, objective_id):
    return (
        f'[Notice] <SHUDEvent_OnNotification> Added notification "New Objective: '
        f'Deliver {current}/{total} SCU of {cargo} to {destination}: " [67890] SomeQueueMetadata '
        f'MissionId: [{mission_id}], ObjectiveId: [{objective_id}]'
    )


def collect_pickup_line(cargo, location, mission_id, objective_id):
    return (
        f'[Notice] <SHUDEvent_OnNotification> Added notification "New Objective: '
        f'Collect {cargo} From {location}: " [67890] SomeQueueMetadata '
        f'MissionId: [{mission_id}], ObjectiveId: [{objective_id}]'
    )


def named_delivery_line(cargo, destination, mission_id, objective_id):
    return (
        f'[Notice] <SHUDEvent_OnNotification> Added notification "New Objective: '
        f'Deliver {cargo} To {destination}: " [67890] SomeQueueMetadata '
        f'MissionId: [{mission_id}], ObjectiveId: [{objective_id}]'
    )


def contract_complete_notification_line(title, mission_id):
    return (
        f'[Notice] <SHUDEvent_OnNotification> Added notification "Contract Complete: {title} : " '
        f'[60] SomeQueueMetadata MissionId: [{mission_id}], ObjectiveId: [] [Team]'
    )


def reward_awarded_line(amount):
    return (
        f'[Notice] <SHUDEvent_OnNotification> Added notification "Awarded {amount} aUEC: " '
        f'[63] SomeQueueMetadata MissionId: [00000000-0000-0000-0000-000000000000], ObjectiveId: [] [Team]'
    )


def objective_completed_line(mission_id, objective_id):
    return (
        f"<ObjectiveUpserted> junk mission_id {mission_id} - objective_id {objective_id} "
        f"- state MISSION_OBJECTIVE_STATE_COMPLETED"
    )


def mission_ended_line(mission_id):
    return f"<MissionEnded> Received MissionEnded push message for: mission_id {mission_id} - mission_state MISSION_STATE_COMPLETED"


def objective_marker_line(mission_id, objective_id, generator="RedWind_Hauling", internal_contract="RedWind_Pyro_Test"):
    return (
        f"<CLocalMissionPhaseMarker::CreateMarker> Creating objective marker: missionId [{mission_id}], "
        f"generator name [{generator}], contract [{internal_contract}], "
        f"contractDefinitionId[a3b93395-78ea-4ef1-ac90-25e85566876c], objectiveId [{objective_id}], "
        f"markerEntityId [745], zoneHostId [771846776362], "
        f"position [x: 23515489.648507, y: -15603578.726855, z: 12705743.427003] [Team_MissionFeatures][Missions]"
    )


def end_mission_line(mission_id, completion_type):
    return f"<EndMission> junk MissionId[{mission_id}] junk CompletionType[{completion_type}] Reason[Mission Ended]"


class ParseContractAcceptedTests(unittest.TestCase):
    def test_extracts_mission_id_and_cleans_title(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        title = "Member Hauler Needed for M Shipment - Ruin Station -> Rod's Fuel 'N Supplies, Orbituary <EM4>[100-4,000 Rep]</EM4>"
        line = contract_accepted_line(title, mission_id)

        event = sc_parser.parse_line(line)

        self.assertEqual(event["type"], "contract_accepted")
        self.assertEqual(event["mission_id"], mission_id)
        self.assertNotIn("<EM4>", event["title"])
        self.assertNotIn("</EM4>", event["title"])
        self.assertIn("Ruin Station", event["title"])

    def test_extracts_rank_and_shipment_size_from_title(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        title = "Member Hauler Needed for M Shipment - Ruin Station -> Rod's Fuel 'N Supplies, Orbituary [100-4,000 Rep]"
        event = sc_parser.parse_line(contract_accepted_line(title, mission_id))

        self.assertEqual(event["rank"], "Member")
        self.assertEqual(event["shipment_size"], "M")
        self.assertEqual(event["route_summary"], "Ruin Station -> Rod's Fuel 'N Supplies, Orbituary")

    def test_ignores_repeated_queue_echo_lines(self):
        # Only the original "Added notification" line should ever parse; a
        # queued/echo notification line must return None (handoff doc section 17).
        line = (
            '<UpdateNotificationItem> Contract Accepted: Member Hauler Needed '
            'MissionId: [ce0c9b65-d7e7-42bb-b94a-4983c9d04d31]'
        )
        self.assertIsNone(sc_parser.parse_line(line))

    def test_direct_shipment_with_hauler_needed_phrasing(self):
        # Confirmed against real Game.log: "Direct" contracts insert an extra
        # word before the size token, which the original single-token regex
        # couldn't handle at all (rank/size/route all came back None).
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        title = "Junior Hauler Needed for Direct M Shipment - Ruin Station -> Canard View [50-1,000 Rep]"
        event = sc_parser.parse_line(contract_accepted_line(title, mission_id))

        self.assertEqual(event["rank"], "Junior")
        self.assertEqual(event["shipment_size"], "M")
        self.assertEqual(event["route_summary"], "Ruin Station -> Canard View")

    def test_direct_shipment_without_hauler_needed_phrasing(self):
        # A second, structurally different title template also seen for
        # "Direct" contracts, with no "Hauler Needed for ... Shipment" phrase
        # at all -- just "{rank} - Direct {size} - {route}".
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        title = "Experienced - Direct M - Everus Harbor -> HUR-L2 Faithful Dream Station [50-4,000 Rep]"
        event = sc_parser.parse_line(contract_accepted_line(title, mission_id))

        self.assertEqual(event["rank"], "Experienced")
        self.assertEqual(event["shipment_size"], "M")
        self.assertEqual(event["route_summary"], "Everus Harbor -> HUR-L2 Faithful Dream Station")

    def test_rank_dash_size_dash_route_without_direct_keyword(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        title = "Senior - M - HUR-L2 Faithful Dream Station -> Baijini Point, Port Tressler [50-8,000 Rep]"
        event = sc_parser.parse_line(contract_accepted_line(title, mission_id))

        self.assertEqual(event["rank"], "Senior")
        self.assertEqual(event["shipment_size"], "M")
        self.assertEqual(event["route_summary"], "HUR-L2 Faithful Dream Station -> Baijini Point, Port Tressler")

    def test_unrecognized_title_template_returns_no_meta_rather_than_a_bad_guess(self):
        # Formats this app doesn't know how to read yet (confirmed present in
        # real Game.log) must come back empty, never a wrong/garbled parse.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        title = "Rookie | Interstellar Large Haul | from ArcCorp Mining Area 061 [50/100/200 Rep]"
        event = sc_parser.parse_line(contract_accepted_line(title, mission_id))

        self.assertIsNone(event["rank"])
        self.assertIsNone(event["shipment_size"])
        self.assertIsNone(event["route_summary"])


class ParseDeliveryObjectiveTests(unittest.TestCase):
    def test_extracts_all_fields(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        objective_id = "dropoff_2a16b664-958f-4a08-8978-b5ee55aa17d4_0"
        line = new_objective_line(0, 172, "Waste", "Rod's Fuel 'N Supplies at the L4 Lagrange of Pyro V", mission_id, objective_id)

        event = sc_parser.parse_line(line)

        self.assertEqual(event["type"], "delivery_objective")
        self.assertEqual(event["mission_id"], mission_id)
        self.assertEqual(event["objective_id"], objective_id)
        self.assertEqual(event["objective_type"], "Dropoff")
        self.assertEqual(event["cargo"], "Waste")
        self.assertEqual(event["current_scu"], 0)
        self.assertEqual(event["total_scu"], 172)
        # The game's own "at the L4 Lagrange of Pyro V" positional suffix is
        # stripped so this matches the plain name used everywhere else
        # (starSystems.json, the route planner) -- see clean_location_name().
        self.assertEqual(event["destination"], "Rod's Fuel 'N Supplies")

    def test_title_is_never_the_source_of_cargo_destinations(self):
        # Regression fixture from handoff doc section 6/24 (Example A): the
        # contract title only mentions 2 destinations, but the mission actually
        # has 4 delivery objectives. The parser must not infer anything from
        # the title -- each destination only ever comes from its own
        # "New Objective" line.
        mission_id = "879becc1-9b7e-4423-90bb-ba0c602c3f6b"
        title = "Member Hauler Needed for S Shipment - Jackson's Swap -> Sunset Mesa, Bueno Ravine"
        deliveries = [
            (0, 7, "Processed Food", "Sunset Mesa", "dropoff_aaa_0"),
            (0, 2, "Processed Food", "Bueno Ravine", "dropoff_aaa_1"),
            (0, 4, "Processed Food", "Shepherd's Rest", "dropoff_aaa_2"),
            (0, 7, "Processed Food", "Chawla's Beach", "dropoff_aaa_3"),
        ]

        accepted_event = sc_parser.parse_line(contract_accepted_line(title, mission_id))
        self.assertNotIn("Shepherd's Rest", accepted_event["title"])
        self.assertNotIn("Chawla's Beach", accepted_event["title"])

        parsed_destinations = set()
        for current, total, cargo, destination, objective_id in deliveries:
            event = sc_parser.parse_line(new_objective_line(current, total, cargo, destination, mission_id, objective_id))
            parsed_destinations.add(event["destination"])

        self.assertEqual(
            parsed_destinations,
            {"Sunset Mesa", "Bueno Ravine", "Shepherd's Rest", "Chawla's Beach"},
        )


class NamedPickupAndItemDeliveryTests(unittest.TestCase):
    # Package-recovery/courier contracts (generators RedWind_RecoverItem,
    # RoughAndReady_Generator) confirmed against real log backups: unlike
    # RedWind_Hauling, these DO name the pickup location, via a "Collect X
    # From Y" line instead of "Deliver X/Y SCU of Z to W".
    def test_collect_from_names_a_pickup_location(self):
        mission_id = "7cfcb4de-5adb-4a20-8e32-405fdb44d164"
        objective_id = "pickup_c11891c4-4476-4192-be6e-0f5f43c7fc22_0"
        event = sc_parser.parse_line(collect_pickup_line("Corundum", "wreck site near Hurston", mission_id, objective_id))

        self.assertEqual(event["type"], "delivery_objective")
        self.assertEqual(event["objective_type"], "Pickup")
        self.assertEqual(event["cargo"], "Corundum")
        self.assertEqual(event["destination"], "wreck site near Hurston")
        self.assertIsNone(event["total_scu"])

    def test_named_delivery_without_scu_count(self):
        mission_id = "7cfcb4de-5adb-4a20-8e32-405fdb44d164"
        objective_id = "dropoff_c11891c4-4476-4192-be6e-0f5f43c7fc22_1"
        event = sc_parser.parse_line(named_delivery_line("Corundum", "a Private Landing Pad", mission_id, objective_id))

        self.assertEqual(event["type"], "delivery_objective")
        self.assertEqual(event["objective_type"], "Dropoff")
        self.assertEqual(event["cargo"], "Corundum")
        self.assertEqual(event["destination"], "a Private Landing Pad")
        self.assertIsNone(event["total_scu"])

    def test_scu_style_delivery_is_not_shadowed_by_the_generic_pattern(self):
        # The generic "Deliver X To Y" pattern must never intercept a real
        # SCU-quantity line -- it's checked strictly after the SCU pattern.
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        objective_id = "dropoff_2a16b664-958f-4a08-8978-b5ee55aa17d4_0"
        event = sc_parser.parse_line(
            new_objective_line(0, 172, "Waste", "Rod's Fuel 'N Supplies at the L4 Lagrange of Pyro V", mission_id, objective_id)
        )
        self.assertEqual(event["total_scu"], 172)
        self.assertEqual(event["current_scu"], 0)


class CleanLocationNameTests(unittest.TestCase):
    def test_strips_above_body_suffix(self):
        self.assertEqual(sc_parser.clean_location_name("Ruin Station above Pyro VI"), "Ruin Station")
        self.assertEqual(sc_parser.clean_location_name("Orbituary above Pyro III"), "Orbituary")

    def test_strips_lagrange_suffix(self):
        self.assertEqual(
            sc_parser.clean_location_name("Checkmate at the L4 Lagrange of Pyro II"), "Checkmate"
        )
        self.assertEqual(
            sc_parser.clean_location_name("Rod's Fuel 'N Supplies at the L4 Lagrange of Pyro V"),
            "Rod's Fuel 'N Supplies",
        )

    def test_names_with_no_known_suffix_are_left_untouched(self):
        # Only the two confirmed, fixed phrasings are stripped -- anything
        # else (including a name that happens to contain "near") stays
        # exactly as the game wrote it, never guessed at.
        self.assertEqual(sc_parser.clean_location_name("wreck site near Hurston"), "wreck site near Hurston")
        self.assertEqual(sc_parser.clean_location_name("a Private Landing Pad"), "a Private Landing Pad")
        self.assertEqual(sc_parser.clean_location_name("Ruin Station"), "Ruin Station")

    def test_blank_returns_empty_string(self):
        self.assertEqual(sc_parser.clean_location_name(""), "")
        self.assertEqual(sc_parser.clean_location_name(None), "")


class RewardDetectionEventsTests(unittest.TestCase):
    # Confirmed against real Game.log: "Contract Complete" carries the real
    # mission_id, and "Awarded X aUEC" follows ~0.04-0.6s later but always
    # with a null-UUID MissionId -- correlation happens in app.py, not here.
    def test_contract_complete_extracts_mission_id(self):
        mission_id = "5fb899c6-9c93-46d9-9c40-c09684193bc9"
        event = sc_parser.parse_line(contract_complete_notification_line("Member Rank - Small Cargo Haul", mission_id))

        self.assertEqual(event["type"], "contract_complete_notification")
        self.assertEqual(event["mission_id"], mission_id)

    def test_contract_complete_with_null_mission_id_is_ignored(self):
        line = contract_complete_notification_line("Some Title", "00000000-0000-0000-0000-000000000000")
        self.assertIsNone(sc_parser.parse_line(line))

    def test_reward_awarded_extracts_amount_with_no_mission_id(self):
        event = sc_parser.parse_line(reward_awarded_line(101000))

        self.assertEqual(event["type"], "reward_awarded")
        self.assertEqual(event["amount"], 101000)
        self.assertNotIn("mission_id", event)


class ObjectiveIdNotGloballyUniqueTests(unittest.TestCase):
    def test_same_objective_family_under_different_missions_stays_distinct(self):
        # handoff doc section 24, Example B vs Example C: the same objective
        # family ID appeared under two different Mission IDs. The parser must
        # always report both mission_id and objective_id together -- callers
        # are responsible for using the composite key.
        family_id = "pickup_2a16b664-958f-4a08-8978-b5ee55aa17d4_0"
        mission_b = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        mission_c = "54dc50b2-be29-4d5e-a8ac-0301727cf6d1"

        event_b = sc_parser.parse_line(objective_completed_line(mission_b, family_id))
        event_c = sc_parser.parse_line(objective_completed_line(mission_c, family_id))

        self.assertEqual(event_b["objective_id"], event_c["objective_id"])
        self.assertNotEqual(event_b["mission_id"], event_c["mission_id"])


class ObjectiveCompletionTests(unittest.TestCase):
    def test_pickup_and_dropoff_prefixes_classify_correctly(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        pickup_event = sc_parser.parse_line(objective_completed_line(mission_id, "pickup_abc_0"))
        dropoff_event = sc_parser.parse_line(objective_completed_line(mission_id, "dropoff_abc_1"))

        self.assertEqual(pickup_event["type"], "objective_completed")
        self.assertEqual(pickup_event["objective_id"], "pickup_abc_0")
        self.assertEqual(dropoff_event["objective_id"], "dropoff_abc_1")


class MissionCompletionTests(unittest.TestCase):
    def test_mission_ended_completed_state(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        event = sc_parser.parse_line(mission_ended_line(mission_id))

        self.assertEqual(event["type"], "mission_completed")
        self.assertEqual(event["mission_id"], mission_id)

    def test_end_mission_complete_is_treated_as_confirmation(self):
        mission_id = "ce0c9b65-d7e7-42bb-b94a-4983c9d04d31"
        event = sc_parser.parse_line(end_mission_line(mission_id, "Complete"))

        # Maps to the same event type as MissionEnded -- the database layer
        # makes this idempotent so it never creates a duplicate completion.
        self.assertEqual(event["type"], "mission_completed")


class MissionAbandonTests(unittest.TestCase):
    def test_end_mission_abandon(self):
        mission_id = "879becc1-9b7e-4423-90bb-ba0c602c3f6b"
        event = sc_parser.parse_line(end_mission_line(mission_id, "Abandon"))

        self.assertEqual(event["type"], "mission_abandoned")
        self.assertEqual(event["mission_id"], mission_id)


class MissionFailTests(unittest.TestCase):
    def test_end_mission_fail_maps_to_failed(self):
        mission_id = "879becc1-9b7e-4423-90bb-ba0c602c3f6b"
        event = sc_parser.parse_line(end_mission_line(mission_id, "Fail"))
        self.assertEqual(event["type"], "mission_failed")

        event2 = sc_parser.parse_line(end_mission_line(mission_id, "Failed"))
        self.assertEqual(event2["type"], "mission_failed")


class ObjectiveMarkerTests(unittest.TestCase):
    def test_extracts_all_fields(self):
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        objective_id = "pickup_488a294f-7665-4c7c-8eaa-7a91d82b245f_2"
        line = objective_marker_line(mission_id, objective_id)

        event = sc_parser.parse_line(line)

        self.assertEqual(event["type"], "objective_marker")
        self.assertEqual(event["mission_id"], mission_id)
        self.assertEqual(event["objective_id"], objective_id)
        self.assertEqual(event["objective_type"], "Pickup")
        self.assertEqual(event["generator"], "RedWind_Hauling")
        self.assertEqual(event["internal_contract"], "RedWind_Pyro_Test")
        self.assertEqual(event["contract_definition_id"], "a3b93395-78ea-4ef1-ac90-25e85566876c")
        self.assertEqual(event["zone_host_id"], "771846776362")
        self.assertAlmostEqual(event["position_x"], 23515489.648507)
        self.assertAlmostEqual(event["position_y"], -15603578.726855)
        self.assertAlmostEqual(event["position_z"], 12705743.427003)

    def test_marker_fires_before_any_completion_or_delivery_line(self):
        # This is the whole point of parsing markers: a pickup objective has
        # no "New Objective" notification of its own (handoff doc section 23),
        # so this is the only way to know it exists before it's completed.
        mission_id = "62352029-d73c-41df-8343-46ac5df4f7bf"
        event = sc_parser.parse_line(objective_marker_line(mission_id, "pickup_abc_0"))
        self.assertEqual(event["objective_type"], "Pickup")


class UnrecognizedLineTests(unittest.TestCase):
    def test_unrelated_line_returns_none(self):
        self.assertIsNone(sc_parser.parse_line("[Notice] Some unrelated engine log line"))


if __name__ == "__main__":
    unittest.main()
