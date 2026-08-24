"""Pure, stateless parsing of Star Citizen Game.log lines into normalized events.

Only the original "Added notification" lines are parsed for contract/objective
text (see handoff doc section 17) -- repeated queue/echo lines
(<UpdateNotificationItem> etc.) never match these patterns, so no line-level
dedup is needed here. Cross-run dedup (e.g. a replayed Contract Accepted after
a restart) is a database concern, not a parser concern -- this module never
looks at prior state.
"""

import re

from models import classify_objective_type

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_LOG_TIMESTAMP_RE = re.compile(r"^<(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z)>")

_CONTRACT_ACCEPTED_RE = re.compile(
    r'\[Notice\]\s+<SHUDEvent_OnNotification>\s+Added notification '
    r'"Contract Accepted:\s*(?P<title>.*?)"\s+\[\d+\].*?'
    r'MissionId:\s*\[(?P<mission_id>[0-9a-fA-F-]{36})\]'
)

_NEW_OBJECTIVE_RE = re.compile(
    r'\[Notice\]\s+<SHUDEvent_OnNotification>\s+Added notification '
    r'"New Objective:\s*Deliver\s+(?P<current>\d+)/(?P<total>\d+)\s+SCU\s+of\s+'
    r'(?P<cargo>.+?)\s+to\s+(?P<destination>.+?):.*?'
    r'MissionId:\s*\[(?P<mission_id>[0-9a-fA-F-]{36})\],\s*'
    r'ObjectiveId:\s*\[(?P<objective_id>[^\]]+)\]'
)

# Package-recovery/courier contracts (generators RedWind_RecoverItem,
# RoughAndReady_Generator) use different phrasing than RedWind_Hauling's SCU
# cargo deliveries -- but unlike RedWind_Hauling, they *do* name the pickup
# location, and their "Deliver" line has no quantity at all (item recovery,
# not commodity SCU). Checked after _NEW_OBJECTIVE_RE so the SCU-specific
# pattern always gets first refusal on lines it should own.
_COLLECT_PICKUP_RE = re.compile(
    r'\[Notice\]\s+<SHUDEvent_OnNotification>\s+Added notification '
    r'"New Objective:\s*Collect\s+(?P<cargo>.+?)\s+[Ff]rom\s+(?P<destination>.+?):.*?'
    r'MissionId:\s*\[(?P<mission_id>[0-9a-fA-F-]{36})\],\s*'
    r'ObjectiveId:\s*\[(?P<objective_id>[^\]]+)\]'
)

_NAMED_DELIVERY_RE = re.compile(
    r'\[Notice\]\s+<SHUDEvent_OnNotification>\s+Added notification '
    r'"New Objective:\s*Deliver\s+(?P<cargo>.+?)\s+[Tt]o\s+(?P<destination>.+?):.*?'
    r'MissionId:\s*\[(?P<mission_id>[0-9a-fA-F-]{36})\],\s*'
    r'ObjectiveId:\s*\[(?P<objective_id>[^\]]+)\]'
)

_OBJECTIVE_COMPLETED_RE = re.compile(
    r"<ObjectiveUpserted>.*?mission_id\s+(?P<mission_id>[0-9a-fA-F-]{36})\s+-\s+"
    r"objective_id\s+(?P<objective_id>\S+)\s+-\s+state\s+MISSION_OBJECTIVE_STATE_COMPLETED"
)

_MISSION_COMPLETED_RE = re.compile(
    r"<MissionEnded>.*?mission_id\s+(?P<mission_id>[0-9a-fA-F-]{36})\s+-\s+"
    r"mission_state\s+MISSION_STATE_COMPLETED"
)

_END_MISSION_RE = re.compile(
    r"<EndMission>.*?MissionId\[(?P<mission_id>[0-9a-fA-F-]{36})\].*?"
    r"CompletionType\[(?P<completion_type>\w+)\]"
)

_TITLE_META_RE = re.compile(
    r"^(?P<rank>\w+).*?for\s+(?P<size>\S+)\s+Shipment\s*-\s*(?P<route>.+?)(?:\s*\[|$)",
    re.IGNORECASE,
)

_OBJECTIVE_MARKER_RE = re.compile(
    r"<CLocalMissionPhaseMarker::CreateMarker>.*?"
    r"missionId\s*\[(?P<mission_id>[0-9a-fA-F-]{36})\].*?"
    r"generator name\s*\[(?P<generator>[^\]]*)\].*?"
    r"contract\s*\[(?P<internal_contract>[^\]]*)\].*?"
    r"contractDefinitionId\s*\[(?P<contract_definition_id>[^\]]*)\].*?"
    r"objectiveId\s*\[(?P<objective_id>[^\]]+)\].*?"
    r"zoneHostId\s*\[(?P<zone_host_id>[^\]]*)\].*?"
    r"position\s*\[x:\s*(?P<x>-?[\d.]+),\s*y:\s*(?P<y>-?[\d.]+),\s*z:\s*(?P<z>-?[\d.]+)\]"
)


def clean_text(text):
    if text is None:
        return ""
    text = _TAG_RE.sub("", text)
    text = _WS_RE.sub(" ", text)
    return text.strip(" :")


def extract_log_timestamp(line):
    match = _LOG_TIMESTAMP_RE.match(line)
    return match.group(1) if match else None


def _parse_title_meta(title):
    match = _TITLE_META_RE.search(title)
    if not match:
        return None, None, None
    return match.group("rank"), match.group("size"), clean_text(match.group("route"))


def parse_line(line):
    """Parse a single Game.log line into a normalized event dict, or None."""
    timestamp = extract_log_timestamp(line)

    match = _CONTRACT_ACCEPTED_RE.search(line)
    if match:
        title = clean_text(match.group("title"))
        rank, shipment_size, route_summary = _parse_title_meta(title)
        return {
            "type": "contract_accepted",
            "mission_id": match.group("mission_id"),
            "title": title,
            "rank": rank,
            "shipment_size": shipment_size,
            "route_summary": route_summary,
            "timestamp": timestamp,
        }

    match = _NEW_OBJECTIVE_RE.search(line)
    if match:
        objective_id = match.group("objective_id")
        return {
            "type": "delivery_objective",
            "mission_id": match.group("mission_id"),
            "objective_id": objective_id,
            "objective_type": classify_objective_type(objective_id),
            "cargo": clean_text(match.group("cargo")),
            "current_scu": int(match.group("current")),
            "total_scu": int(match.group("total")),
            "destination": clean_text(match.group("destination")),
            "timestamp": timestamp,
        }

    match = _COLLECT_PICKUP_RE.search(line)
    if match:
        objective_id = match.group("objective_id")
        return {
            "type": "delivery_objective",
            "mission_id": match.group("mission_id"),
            "objective_id": objective_id,
            "objective_type": classify_objective_type(objective_id),
            "cargo": clean_text(match.group("cargo")),
            "current_scu": None,
            "total_scu": None,
            "destination": clean_text(match.group("destination")),
            "timestamp": timestamp,
        }

    match = _NAMED_DELIVERY_RE.search(line)
    if match:
        objective_id = match.group("objective_id")
        return {
            "type": "delivery_objective",
            "mission_id": match.group("mission_id"),
            "objective_id": objective_id,
            "objective_type": classify_objective_type(objective_id),
            "cargo": clean_text(match.group("cargo")),
            "current_scu": None,
            "total_scu": None,
            "destination": clean_text(match.group("destination")),
            "timestamp": timestamp,
        }

    match = _OBJECTIVE_COMPLETED_RE.search(line)
    if match:
        return {
            "type": "objective_completed",
            "mission_id": match.group("mission_id"),
            "objective_id": match.group("objective_id"),
            "timestamp": timestamp,
        }

    match = _MISSION_COMPLETED_RE.search(line)
    if match:
        return {
            "type": "mission_completed",
            "mission_id": match.group("mission_id"),
            "timestamp": timestamp,
        }

    match = _END_MISSION_RE.search(line)
    if match:
        completion_type = match.group("completion_type").lower()
        mission_id = match.group("mission_id")
        if completion_type == "abandon":
            return {"type": "mission_abandoned", "mission_id": mission_id, "timestamp": timestamp}
        if completion_type.startswith("fail"):
            return {"type": "mission_failed", "mission_id": mission_id, "timestamp": timestamp}
        if completion_type == "complete":
            # Confirmation only -- MissionEnded/MISSION_STATE_COMPLETED is the
            # primary completion signal (handoff doc section 9). Re-emitting
            # mission_completed here is safe because the database upsert is
            # idempotent, and it also covers cases where MissionEnded is missed.
            return {"type": "mission_completed", "mission_id": mission_id, "timestamp": timestamp}
        return None

    match = _OBJECTIVE_MARKER_RE.search(line)
    if match:
        objective_id = match.group("objective_id")
        return {
            "type": "objective_marker",
            "mission_id": match.group("mission_id"),
            "objective_id": objective_id,
            "objective_type": classify_objective_type(objective_id),
            "generator": match.group("generator") or None,
            "internal_contract": match.group("internal_contract") or None,
            "contract_definition_id": match.group("contract_definition_id") or None,
            "zone_host_id": match.group("zone_host_id") or None,
            "position_x": float(match.group("x")),
            "position_y": float(match.group("y")),
            "position_z": float(match.group("z")),
            "timestamp": timestamp,
        }

    return None
