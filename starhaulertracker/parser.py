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

# "Contract Complete" carries the real mission_id; the "Awarded X aUEC" line
# that follows a fraction of a second later never does (always the null
# UUID) -- callers correlate the two by proximity in time (see app.py). Both
# confirmed against real Game.log: the null UUID is filtered out here so a
# caller never receives a fake "match".
_NULL_MISSION_ID = "00000000-0000-0000-0000-000000000000"

_CONTRACT_COMPLETE_NOTIFICATION_RE = re.compile(
    r'\[Notice\]\s+<SHUDEvent_OnNotification>\s+Added notification '
    r'"Contract Complete:.*?"\s+\[\d+\].*?'
    r'MissionId:\s*\[(?P<mission_id>[0-9a-fA-F-]{36})\]'
)

_REWARD_AWARDED_RE = re.compile(
    r'\[Notice\]\s+<SHUDEvent_OnNotification>\s+Added notification '
    r'"Awarded\s+(?P<amount>\d+)\s+aUEC:'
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

# Tried in order; the first to match wins. Confirmed against real Game.log:
# hauling contract titles come in several structurally different templates
# ("Direct" is one keyword among a few that changes the shape, not just an
# extra word slotted into the same pattern), and this app only knows how to
# read the ones below -- other title styles (bounty, mining, investigation,
# "Interstellar" pipe-delimited hauling, etc.) intentionally return no
# rank/size/route rather than force a bad match onto them.
_TITLE_META_PATTERNS = (
    # "Member Hauler Needed for M Shipment - Ruin Station -> X"
    # "Junior Hauler Needed for Direct M Shipment - Ruin Station -> Canard View"
    re.compile(
        r"^(?P<rank>\w+).*?for\s+(?:Direct\s+)?(?P<size>\S+)\s+Shipment\s*-\s*(?P<route>.+?)(?:\s*\[|$)",
        re.IGNORECASE,
    ),
    # "Experienced - Direct M - Everus Harbor -> HUR-L2 Faithful Dream Station"
    # "Senior - M - HUR-L2 Faithful Dream Station -> Baijini Point, Port Tressler"
    re.compile(
        r"^(?P<rank>\w+)\s*-\s*(?:Direct\s+)?(?P<size>\S+)\s*-\s*(?P<route>.+?)(?:\s*\[|$)",
        re.IGNORECASE,
    ),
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


# The stock game's own "New Objective" notification names a destination with
# its position baked in -- "<Name> above <Body>" for an orbiting station,
# "<Name> at the L<n> Lagrange of <Body>" for a Lagrange point -- rather than
# just the name. Confirmed against real Game.log across many contracts, not
# a one-off. Only these two fixed, known phrasings are stripped; anything
# else is left exactly as the game wrote it.
_ABOVE_SUFFIX_RE = re.compile(r"^(.+?)\s+above\s+.+$", re.IGNORECASE)
_LAGRANGE_SUFFIX_RE = re.compile(r"^(.+?)\s+at\s+the\s+L\d+\s+Lagrange\s+(?:[Pp]oint\s+)?of\s+.+$", re.IGNORECASE)


def clean_location_name(text):
    """clean_text(), plus stripping the positional suffix above -- so a
    destination parsed straight off a "New Objective" line matches the same
    place's plain name in starSystems.json, the location autocomplete, and
    the route planner."""
    name = clean_text(text)
    for pattern in (_ABOVE_SUFFIX_RE, _LAGRANGE_SUFFIX_RE):
        match = pattern.match(name)
        if match:
            return match.group(1).strip()
    return name


def extract_log_timestamp(line):
    match = _LOG_TIMESTAMP_RE.match(line)
    return match.group(1) if match else None


def _parse_title_meta(title):
    for pattern in _TITLE_META_PATTERNS:
        match = pattern.search(title)
        if match:
            return match.group("rank"), match.group("size"), clean_text(match.group("route"))
    return None, None, None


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
            "destination": clean_location_name(match.group("destination")),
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
            "destination": clean_location_name(match.group("destination")),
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
            "destination": clean_location_name(match.group("destination")),
            "timestamp": timestamp,
        }

    match = _CONTRACT_COMPLETE_NOTIFICATION_RE.search(line)
    if match:
        mission_id = match.group("mission_id")
        if mission_id != _NULL_MISSION_ID:
            return {
                "type": "contract_complete_notification",
                "mission_id": mission_id,
                "timestamp": timestamp,
            }
        return None

    match = _REWARD_AWARDED_RE.search(line)
    if match:
        return {
            "type": "reward_awarded",
            "amount": int(match.group("amount")),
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
