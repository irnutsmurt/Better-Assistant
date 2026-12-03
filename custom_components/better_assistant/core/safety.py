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


# Home Assistant's on/off intents for these devices: HassTurnOn locks a lock and opens a cover; HassTurnOff
# unlocks a lock and closes a cover. Securing is always safe to ask for in a list; letting people in is not.
_SECURES = {"lock": "HassTurnOn", "cover": "HassTurnOff"}


def lets_in(entity_id: str, device_class: str | None, intent: str, extra: Iterable[str] = ()) -> bool:
    """True when this intent on this device could let someone in or otherwise isn't a securing action:
    unlocking, opening a door, gate or garage, anything on an alarm panel, valve or siren."""
    if not is_sensitive(entity_id, device_class, extra):
        return False
    return _SECURES.get(entity_id.split(".", 1)[0]) != intent


def is_infrastructure(entity_id: str, name: str) -> bool:
    """Power for network gear, servers and storage: turning it off by voice can cut off the internet and Home
    Assistant itself, so it is never switched off by voice (on is fine)."""
    from .discovery import NETWORK_GEAR  # noqa: PLC0415
    return entity_id.split(".", 1)[0] == "switch" and bool(NETWORK_GEAR.search(name or ""))
