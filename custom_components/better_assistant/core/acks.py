"""How a successful device command is acknowledged, Google Assistant style. Pure Python.

  short:        "Okay."
  descriptive:  "Turning off the kitchen lights."
  native:       Home Assistant's own words ("Turned off the lights")

Only for straightforward, successful device commands. Errors, questions back, warnings, security replies and
answers that carry information are never shortened; callers decide eligibility, this only words it.
Opening or unlocking something sensitive is always described, never just "Okay."
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

SHORT, DESCRIPTIVE, NATIVE = "short", "descriptive", "native"
STYLES = (SHORT, DESCRIPTIVE, NATIVE)
DEFAULT_STYLE = SHORT

# Home Assistant intents that are plain device actions; their reply carries no information worth keeping.
ACTION_INTENTS = frozenset({
    "HassTurnOn", "HassTurnOff", "HassToggle", "HassLightSet", "HassSetPosition", "HassMediaPause",
    "HassMediaUnpause", "HassMediaNext", "HassMediaPrevious", "HassSetVolume", "HassSetVolumeRelative",
    "HassMediaPlayerMute", "HassMediaPlayerUnmute", "HassFanSetSpeed", "HassClimateSetTemperature",
    "HassVacuumStart", "HassVacuumReturnToBase", "HassLawnMowerStartMowing", "HassLawnMowerDock",
})

_VERBS = {  # (intent, domain or "*") -> present participle
    ("HassTurnOn", "cover"): "Opening", ("HassTurnOff", "cover"): "Closing",
    ("HassTurnOn", "lock"): "Locking", ("HassTurnOff", "lock"): "Unlocking",
    ("HassTurnOn", "valve"): "Opening", ("HassTurnOff", "valve"): "Closing",
    ("HassTurnOn", "*"): "Turning on", ("HassTurnOff", "*"): "Turning off", ("HassToggle", "*"): "Switching",
    ("HassLightSet", "*"): "Setting", ("HassSetPosition", "*"): "Setting", ("HassMediaPause", "*"): "Pausing",
    ("HassMediaUnpause", "*"): "Resuming", ("HassMediaNext", "*"): "Skipping", ("HassMediaPrevious", "*"): "Going back on",
    ("HassSetVolume", "*"): "Setting the volume on", ("HassSetVolumeRelative", "*"): "Changing the volume on",
    ("HassMediaPlayerMute", "*"): "Muting", ("HassMediaPlayerUnmute", "*"): "Unmuting",
    ("HassFanSetSpeed", "*"): "Setting", ("HassClimateSetTemperature", "*"): "Setting",
    ("HassVacuumStart", "*"): "Starting", ("HassVacuumReturnToBase", "*"): "Sending back",
    ("HassLawnMowerStartMowing", "*"): "Starting", ("HassLawnMowerDock", "*"): "Docking",
}
_PLURAL = {"light": "lights", "switch": "switches", "fan": "fans", "cover": "covers", "media_player": "players",
           "lock": "locks", "climate": "thermostats", "valve": "valves", "vacuum": "vacuums"}
_KIND = {"light": "lights", "fan": "fans", "cover": "blinds", "media_player": "TVs and speakers"}


@dataclass
class Done:
    """What a successful command did."""
    intent: str
    entities: Sequence[tuple[str, str]]          # (entity_id, name)
    area: str | None = None                      # the area it was aimed at, if it was aimed at one
    floor: str | None = None


def _spoken(name: str) -> str:
    """"Front door" -> "front door" mid-sentence; "TV" and "PlayStation" stay as they are."""
    return name[:1].lower() + name[1:] if name and name == name.capitalize() else name


def describe(done: Done) -> str | None:
    """"Turning off the kitchen lights." / "Turning off the TV." / "Turning on 3 lights." None if unsure."""
    domains = {eid.split(".", 1)[0] for eid, _ in done.entities}
    domain = next(iter(domains)) if len(domains) == 1 else "*"
    verb = _VERBS.get((done.intent, domain)) or _VERBS.get((done.intent, "*"))
    if not verb or not done.entities:
        return None
    place = done.area or done.floor
    if len(done.entities) == 1 and not (place and domain in _KIND and done.intent in ("HassTurnOn", "HassTurnOff")):
        what = f"the {_spoken(done.entities[0][1])}"
    elif place and domain in _KIND:
        what = f"the {_spoken(place)} {_KIND[domain]}"
    elif place:
        what = f"everything in the {_spoken(place)}"
    else:
        what = f"{len(done.entities)} {_PLURAL.get(domain, 'devices')}"
    return f"{verb} {what}."


def acknowledge(style: str, done: Done, native_speech: str, *, sensitive: bool = False) -> str:
    """The words to say for a successful command in this style."""
    if style == NATIVE:
        return native_speech
    described = describe(done)
    if style == DESCRIPTIVE or sensitive:
        return described or native_speech
    return "Okay."
