"""Matches the agent's own sentences (sentences/*.yaml) with hassil. No Home Assistant imports;
hassil and PyYAML ship with Home Assistant's conversation integration."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from hassil import Intents, TextSlotList, recognize_best

from .normalize import soften, tidy

SENTENCES = Path(__file__).resolve().parent.parent / "sentences"
TIMER_INTENTS = {"HassStartTimer", "HassIncreaseTimer", "HassDecreaseTimer"}

# Which settings-page feature switch each intent belongs to (by name prefix).
INTENT_FEATURE = {"Music": "music", "Calendar": "calendar", "Room": "rooms_lights", "Delayed": "rooms_lights",
                  "Light": "rooms_lights", "Climate": "thermostat", "Outside": "cameras_outside",
                  "Camera": "cameras_outside", "Tv": "tv", "Bed": "bed", "Health": "health",
                  "Battery": "health", "Guest": "guest_mode", "Night": "night_mode", "Broadcast": "broadcast"}

# Lists filled at run time from the house (names of areas, speakers, apps, ...). Every one is always
# passed (a placeholder when empty) so hassil never sees a missing list.
DYNAMIC_LISTS = ("person", "area", "music_target", "calendar", "light_target", "place", "camera", "tv",
                 "tv_source", "tv_app", "bed_preset", "climate_mode", "climate_preset", "battery_thing",
                 "help_topic", "door", "reading_area", "switch_light_area", "vacuum")
_EMPTY = "\u0000"


def feature_of(intent: str) -> str | None:
    return next((f for prefix, f in INTENT_FEATURE.items() if intent.startswith(prefix)), None)


@dataclass
class Match:
    intent: str
    slots: dict[str, Any]


def _load_files(language: str) -> dict[str, Any]:
    merged: dict[str, Any] = {"language": language, "intents": {}, "lists": {}}
    for path in sorted(SENTENCES.glob(f"*{language}.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for intent in (data.get("intents") or {}).values():
            for block in intent.get("data") or []:
                block["sentences"] = [soften(s) for s in block.get("sentences") or []]
        for name, intent in (data.get("intents") or {}).items():
            if name in merged["intents"]:              # casual_en.yaml adds wordings to an existing intent
                merged["intents"][name]["data"] = merged["intents"][name]["data"] + (intent.get("data") or [])
            else:
                merged["intents"][name] = intent
        merged["lists"].update(data.get("lists") or {})
    return merged


@lru_cache(maxsize=4)
def _raw(language: str) -> dict[str, Any]:
    return _load_files(language)


@lru_cache(maxsize=16)
def load(language: str = "en", disabled: frozenset[str] = frozenset()) -> Intents:
    """Parsed sentence templates without the intents of switched-off features (blocking file read
    on first use: call once from an executor)."""
    raw = _raw(language)
    intents = {k: v for k, v in raw["intents"].items() if feature_of(k) not in disabled}
    return Intents.from_dict({**raw, "intents": intents})


def recognize(text: str, people: list[str] | tuple[str, ...] = (), language: str = "en",
              lists: dict[str, list[str] | dict[str, str]] | None = None,
              disabled: set[str] | frozenset[str] = frozenset()) -> Match | None:
    """lists: name -> spoken values, or {spoken: value}."""
    t = re.sub(r"\s+", " ", text.strip().strip(".!?")).strip()
    if not t:
        return None
    given = dict(lists or {})
    if people:
        given["person"] = list(people)
    slot_lists = {}
    for name in DYNAMIC_LISTS:
        values = given.get(name) or [_EMPTY]
        if isinstance(values, dict):
            slot_lists[name] = TextSlotList.from_tuples([(k, v) for k, v in values.items()] or [(_EMPTY, _EMPTY)])
        else:
            slot_lists[name] = TextSlotList.from_strings([v for v in values if v] or [_EMPTY])
    intents = load(language, frozenset(disabled))
    result = recognize_best(t, intents, slot_lists=slot_lists)
    if result is None and (tidied := tidy(t)) and tidied.lower() != t.lower():
        result = recognize_best(tidied, intents, slot_lists=slot_lists)    # "hey um cancel my alarm please"
    if result is None:
        return None
    slots = {k: v.value for k, v in result.entities.items()}
    for k, v in list(slots.items()):
        if isinstance(v, str):
            slots[k] = v.strip(" ,.")
        elif isinstance(v, float) and v.is_integer():
            slots[k] = int(v)
    if result.intent.name == "MessageLeave" and "person" not in slots:
        m = re.match(r"^for (\S+(?: \S+)?) (?:that|saying) (.+)$", slots.get("text", ""), re.I)
        if m:                                             # "leave a message for <someone unknown> that ..."
            return Match("UnknownPerson", {"name": m.group(1), "text": m.group(2)})
    return Match(result.intent.name, slots)


@lru_cache(maxsize=4)
def _fixed_lists(language: str) -> dict[str, dict[str, Any]]:
    """The sentence files' own value lists ("the weekend" -> "this weekend"), for keyword matching."""
    out: dict[str, dict[str, Any]] = {}
    for name, spec in (_raw(language).get("lists") or {}).items():
        values = (spec or {}).get("values") if isinstance(spec, dict) else None
        if values:
            out[name] = {(v["in"] if isinstance(v, dict) else str(v)): (v["out"] if isinstance(v, dict) else v)
                         for v in values}
    return out


def recognize_loosely(text: str, people: list[str] | tuple[str, ...] = (), language: str = "en",
                      lists: dict[str, list[str] | dict[str, str]] | None = None,
                      disabled: set[str] | frozenset[str] = frozenset()) -> Match | None:
    """The last try, after the sentence patterns and Home Assistant's own both missed (often broken
    grammar): keyword understanding (core/keywords.py)."""
    from .keywords import understand  # noqa: PLC0415
    given = {k: v for k, v in (lists or {}).items() if v}
    if people:
        given["person"] = list(people)
    found = understand(text, {**_fixed_lists(language), **given}, set(load(language, frozenset(disabled)).intents),
                       language)
    return Match(found[0], found[1]) if found else None
