"""Strict delivery state machine enforced server-side."""

ALL_STATUSES = {
    "CREATED",
    "ASSIGNED",
    "ACCEPTED",
    "ARRIVED_PICKUP",
    "PICKED_UP",
    "IN_TRANSIT",
    "ARRIVED_DROP",
    "DELIVERED",
    "FAILED",
    "CANCELLED",
}

ACTIVE_TRACKING_STATUSES = {
    "ACCEPTED",
    "ARRIVED_PICKUP",
    "PICKED_UP",
    "IN_TRANSIT",
    "ARRIVED_DROP",
}

TERMINAL_STATUSES = {"DELIVERED", "FAILED", "CANCELLED"}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "CREATED": {"ASSIGNED", "CANCELLED"},
    "ASSIGNED": {"ACCEPTED", "ASSIGNED", "CANCELLED", "CREATED"},
    "ACCEPTED": {"ARRIVED_PICKUP", "FAILED", "CANCELLED"},
    "ARRIVED_PICKUP": {"PICKED_UP", "FAILED", "CANCELLED"},
    "PICKED_UP": {"IN_TRANSIT", "ARRIVED_DROP", "FAILED"},
    "IN_TRANSIT": {"ARRIVED_DROP", "FAILED"},
    "ARRIVED_DROP": {"DELIVERED", "FAILED"},
    "DELIVERED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}


def is_valid_transition(from_status: str, to_status: str) -> bool:
    if to_status not in ALL_STATUSES:
        return False
    return to_status in ALLOWED_TRANSITIONS.get(from_status, set())
