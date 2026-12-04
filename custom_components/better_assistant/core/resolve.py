"""Which device a spoken name means. Pure Python: callers pass the devices and rooms.

  "the lamp" said in the living room        -> that room's Lamp
  "the lamp" where there is none, two elsewhere -> ask which (several)
  "the lamp in the bedroom"                 -> the bedroom's Lamp      (an explicit room wins over the speaker's)
  "the living room fan"                     -> the living room's only fan  (a kind of device in a named room)
  "the ceiling light" said in the kitchen   -> "Kitchen ceiling"        (part of a name, in the speaker's room)
  "the kitchen lights", "the lights"        -> nothing: a whole room is Home Assistant's (and our room commands')

The result keeps every candidate, so a question back ("Which lamp, …?") can be followed up later (M3).
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

GENERIC = frozenset({"light", "lights", "the", "my", "our", "a", "an"})
KIND_WORDS = {"fan": "fan", "fans": "fan", "tv": "tv", "television": "tv", "telly": "tv", "speaker": "speaker",
              "plug": "plug", "heater": "plug"}
_SEPARATORS = (" in the ", " on the ", " in ", " on ")


@dataclass
class Device:
    entity_id: str
    names: frozenset[str]          # lower-case name and aliases
    area: str | None
    kind: str | None = None        # "fan", "tv", "speaker", "plug" or None

    @property
    def words(self) -> set[str]:
        return {w.replace("'s", "") for n in self.names for w in n.split()} | {w for n in self.names for w in n.split()}


@dataclass
class Resolution:
    devices: list[Device] = field(default_factory=list)    # one: act on it; several: ask which
    places: list[str] | None = None                          # the room(s)/floor named, if any
    hidden: bool = False                                     # found only among devices hidden from Assist


def split_place(phrase: str, places: dict[str, list[str]]) -> tuple[list[str] | None, str]:
    """("lamp in the bedroom") -> (bedroom's area ids, "lamp"); ("living room fan") -> (living room, "fan").
    places: every spoken room/floor name -> area ids."""
    p = " ".join(phrase.lower().split())
    for name in sorted(places, key=len, reverse=True):
        for sep in _SEPARATORS:
            if p.endswith(f"{sep}{name}"):
                return places[name], p[: -len(sep + name)].strip()
        if p == name:
            return places[name], ""
        if p.startswith(f"{name} "):
            return places[name], p[len(name) + 1:].strip()
    return None, p


def resolve(phrase: str, devices: Iterable[Device], places: dict[str, list[str]], here: str | None) -> Resolution:
    """The device(s) a spoken name means, or no devices when it names a room, nothing, or something only Home
    Assistant can tell (left to it)."""
    if " and " in f" {phrase} ":
        return Resolution()                                  # a list: the compound command logic's
    named_areas, thing = split_place(phrase, places)
    if not thing:
        return Resolution()                                  # a whole room or floor
    room_words = {w for n in places for w in n.split()}
    devices = list(devices)
    scope = [d for d in devices if d.area in named_areas] if named_areas else devices
    exact = [d for d in scope if thing in d.names]
    if exact:
        if named_areas:
            return Resolution(exact, named_areas)
        mine = [d for d in exact if here and d.area == here]
        return Resolution(mine or exact)
    words = {w for w in thing.split() if w not in GENERIC and w not in room_words}
    if not words:
        return Resolution()                                  # "the lights": Home Assistant's area command
    kind = KIND_WORDS.get(next(iter(words))) if len(words) == 1 else None
    pool = scope if named_areas else [d for d in devices if here and d.area == here]
    partial = [d for d in pool if (kind and d.kind == kind) or words <= d.words]
    return Resolution(partial, named_areas)
