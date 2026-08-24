"""Shared constants for mission/objective status and type values."""

STATUS_ACTIVE = "Active"
STATUS_COMPLETED = "Completed"
STATUS_ABANDONED = "Abandoned"
STATUS_FAILED = "Failed"

MISSION_STATUSES = (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_ABANDONED, STATUS_FAILED)

OBJECTIVE_TYPE_PICKUP = "Pickup"
OBJECTIVE_TYPE_DROPOFF = "Dropoff"
OBJECTIVE_TYPE_PHASE = "Phase"
OBJECTIVE_TYPE_UNKNOWN = "Unknown"

RANKS = ("Junior", "Member", "Experienced", "Senior", "Master")


def classify_objective_type(objective_id: str) -> str:
    if objective_id.startswith("pickup_"):
        return OBJECTIVE_TYPE_PICKUP
    if objective_id.startswith("dropoff_"):
        return OBJECTIVE_TYPE_DROPOFF
    if objective_id.startswith("phase_"):
        return OBJECTIVE_TYPE_PHASE
    return OBJECTIVE_TYPE_UNKNOWN


def parse_reward_input(raw):
    """Normalize manual reward input ("745 250", "745,250") to an int, or None if blank.

    Raises ValueError if the input contains anything but digits/spaces/commas/dots.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    cleaned = text.replace(" ", "").replace(",", "").replace(".", "")
    if not cleaned.isdigit():
        raise ValueError(f"Invalid reward value: {raw!r}")
    return int(cleaned)
