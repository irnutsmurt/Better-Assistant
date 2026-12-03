"""Which devices are too sensitive for anything but an exact, deliberate request. Pure Python.

Home Assistant 2026.11's gazetteer matcher reads near-miss names ("the frunt door") and lists. That is welcome
for lights and fans, and wrong for anything that lets people in: a misheard sentence must never unlock a door.
So a near-miss reading that touches one of these devices is refused, and the person is asked for the exact name.
"""
from __future__ import annotations

from collections.abc import Iterable

SENSITIVE_DOMAINS = frozenset({"lock", "alarm_control_panel", "valve", "siren"})
SENSITIVE_COVER_CLASSES = frozenset({"garage", "door", "gate"})


def is_sensitive(entity_id: str, device_class: str | None = None, extra: Iterable[str] = ()) -> bool:
    """Locks, alarm panels, valves, sirens, garage doors, doors, gates, and anything listed in `extra`
    (protected doors, devices the owner excluded)."""
    domain = entity_id.split(".", 1)[0]
    return (domain in SENSITIVE_DOMAINS
            or (domain == "cover" and (device_class or "") in SENSITIVE_COVER_CLASSES)
            or entity_id in set(extra))
