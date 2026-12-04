"""Conversation agent. Pipeline for each sentence that reaches it:

  "what did you hear" -> own sentences (reminders, alarms, notes, messages, stopwatch, timer
  wordings; matched with hassil) -> compound commands -> local answers -> question / command guards -> web search

Use it as the agent of an Assist pipeline with "prefer handling commands locally" on, so Home
Assistant's own commands run first and only the leftovers come here."""
from __future__ import annotations

import contextvars

import logging
import re

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, entity_registry as er, intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BetterAssistantConfigEntry, native
from .const import (
    DOMAIN,
    CONF_API_KEY,
    OPT_ACK,
    OPT_ASSISTANT_FIRST,
    DEFAULTS,
    OPT_COMPOUND,
    OPT_COUNTRY,
    OPT_MAX_PARTS,
    OPT_MONTHLY_CAP,
    OPT_QUESTION_GUARD,
    OPT_SPEAK_SOURCE,
    OPT_WEB_SEARCH,
)
from .core import search
from .core.extras import fun_answer, is_what_did_you_hear, time_in_place
from .core.guards import (ROOM_WORDS, about_the_house, command_shaped, device_kinds, explicit_lookup, general_knowledge,
                          is_question, looks_like_command, on_off_name, plan_compound)
from .core.normalize import tidy

_SAID: contextvars.ContextVar[str] = contextvars.ContextVar("better_assistant_said", default="")
from .core.router import local_answer
from .core import acks, resolve
from .core.safety import is_infrastructure, is_sensitive, lets_in
from .skills import ACTS, HANDLED
from .core.security import split_oneshot
from .house import GUEST_REPLY, SCHEDULE_REFUSED
from .security import GUEST_ADMIN_ONLY
from .voice_diag import note
from .core.timeparse import city_zone, world_clock
from .sensor import device_info

_LOGGER = logging.getLogger(__name__)

DIDNT_CATCH = "Sorry, I didn't catch that."
NOT_UNDERSTOOD = "Sorry, I didn't understand that."
# Our own commands that may be one part of a list. Not ones that open or unlock, change guest mode, need a
# passphrase, ask something back, or wrap another command.
COMPOUND_SKILLS = frozenset({
    "AlarmCancel", "AlarmSet", "AlarmStop", "BedFlatten", "BedNumber", "BedPreset", "BedRaise", "BedSleep",
    "CameraClose", "ClimateCooler", "ClimateMode", "ClimatePreset", "ClimateWarmer", "DoorClose", "LightBrighten",
    "LightCooler", "LightDim", "LightWarmer", "MusicLouder", "MusicPlay", "MusicQuieter", "MusicSleep", "MusicStop",
    "NightOff", "NightOn", "NoteAdd", "ReminderAdd", "RoomAllOff", "RoomOff", "RoomOn", "StopwatchStart", "StopwatchStop",
    "TvApp", "TvSource",
})
# Home Assistant's own intents that guest mode refuses, like ours for notes and lists.
NATIVE_GUEST_BLOCKED = frozenset({"HassListAddItem", "HassListCompleteItem", "HassListRemoveItem",
                                  "HassShoppingListAddItem", "HassShoppingListCompleteItem"})
# Our own plain device commands: acknowledged in the chosen style once every device call went through.
# Not climate (the reply says the new temperature), night mode (says what changed) or doors (security).
OWN_DEVICE_INTENTS = frozenset({"RoomAllOff", "RoomOff", "RoomOn", "LightDim", "LightBrighten", "LightWarmer", "LightCooler",
                                "TvApp", "TvSource", "BedRaise", "BedFlatten", "BedPreset", "BedNumber",
                                "MusicLouder", "MusicQuieter", "MusicStop", "CameraClose"})
# What the keyword fallback (broken grammar) may do: answer anything, but act on a device only for a sentence
# shaped like a request, never one that mentions a delay ("close the music in half hour" isn't "stop now"),
# and change a thermostat's mode or preset only when "mode" or "preset" was said ("sleep score" isn't one).
KEYWORD_ACTIONS = frozenset({
    "RoomOff", "RoomOn", "RoomAllOff", "LightDim", "LightBrighten", "LightWarmer", "LightCooler", "ClimateWarmer",
    "ClimateCooler", "ClimateMode", "ClimatePreset", "ClimateSet", "TvApp", "TvSource", "BedRaise", "BedFlatten",
    "BedPreset", "BedNumber", "MusicPlay", "MusicStop", "MusicLouder", "MusicQuieter", "MusicMove", "CameraShow",
    "CameraClose", "NightOn", "NightOff", "DoorClose"})
_DELAY = re.compile(r"\b(in|after|when (?:pass|it'?s been)) (?:a |an |half |one |\d+ |[a-z]+ )?(?:half )?"
                    r"(?:hour|minutes?|mins?|seconds?)\b|\bin half (?:an )?hour\b", re.I)


def keyword_may_act(intent_name: str, text: str) -> bool:
    if intent_name not in KEYWORD_ACTIONS:
        return True
    if not command_shaped(text) or _DELAY.search(text):
        return False
    if intent_name in ("ClimateMode", "ClimatePreset") and not re.search(r"\b(mode|preset)\b", text, re.I):
        return False
    return True


# Asking about a sensitive device is fine; only acting on one is refused for near-miss names.
NATIVE_QUERIES = frozenset({"HassGetState", "HassClimateGetTemperature", "HassGetWeather", "HassTimerStatus",
                            "HassGetCurrentDate", "HassGetCurrentTime"})
# Home Assistant errors worth repeating: it understood the request but the device or room didn't fit.
USEFUL_NATIVE_ERRORS = frozenset({intent.IntentResponseErrorCode.NO_VALID_TARGETS,
                                  intent.IntentResponseErrorCode.FAILED_TO_HANDLE})
INFRA_REPLY = ("I don't turn off network or server power by voice: it could cut off the internet and Home Assistant. "
               "You can switch it in the Home Assistant app.")
FAILURES = {
    "cap": "I've used up this month's searches, so I can't look that up until next month.",
    "empty": "I couldn't find a clear answer to that.",
    "auth": "The Brave Search API key was refused. Please check it in the integration settings.",
}


async def async_setup_entry(hass: HomeAssistant, entry: BetterAssistantConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([BetterAssistantAgent(entry)])


class BetterAssistantAgent(conversation.ConversationEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = conversation.ConversationEntityFeature(0)

    def __init__(self, entry: BetterAssistantConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = device_info(entry)

    @property
    def supported_languages(self) -> str:
        return "*"

    def _opt(self, key: str):
        return self._entry.options.get(key, DEFAULTS[key])

    def _home_names(self) -> set[str]:
        """Names and aliases of exposed entities and of areas, lower-case."""
        names: set[str] = set()
        ents = er.async_get(self.hass)
        for state in self.hass.states.async_all():
            if not async_should_expose(self.hass, conversation.DOMAIN, state.entity_id):
                continue
            names.add(state.name.lower())
            reg = ents.async_get(state.entity_id)
            if reg:
                names.update(a.lower() for a in reg.aliases if isinstance(a, str))
        for area in ar.async_get(self.hass).async_list_areas():
            names.add(area.name.lower())
            names.update(a.lower() for a in area.aliases)
        return {n for n in names if len(n) > 2}

    # ----------------------------------------------------------- compound commands
    async def _compound(self, text: str, user_input: conversation.ConversationInput,
                        chat_log: conversation.ChatLog) -> str | None:
        """Run 'A and B then C' as separate commands, but only once every part has been checked: Home
        Assistant would run it (its own commands, sentence triggers) or it's one of ours that is safe in a
        list. Nothing runs if any part fails the check, or if the check itself can't be made."""
        if not command_shaped(text):                         # "he said turn off the TV and the lamp"
            return None
        plan = plan_compound(text, self._home_names(), int(self._opt(OPT_MAX_PARTS)))
        if not plan:
            return None
        protected = self._protected()
        skills = self._entry.runtime_data.skills
        steps: list[tuple[str, object]] = []
        for i, part in enumerate(plan):
            try:
                found = await native.async_check(self.hass, native.with_text(user_input, part), chat_log)
            except native.Unavailable:
                _LOGGER.debug("Can't check %r, so none of %r runs", part, text, exc_info=True)
                return None
            if found:
                for eid in found.entities:
                    state = self.hass.states.get(eid)
                    if lets_in(eid, state.attributes.get("device_class") if state else None, found.intent or "",
                               protected):
                        if eid == self._guest_switch():
                            return "I didn't do any of that. Guest mode can't be changed as part of a list."
                        label = state.name if state else eid
                        return (f"I didn't do any of that. I only open or unlock the {label} when it's asked for "
                                f"on its own.")
                steps.append((part, found))
                continue
            own = skills.recognize(part) if skills else None
            if own and own.intent in COMPOUND_SKILLS and not skills.guest_blocks(own.intent):
                steps.append((part, own))
                continue
            named = self._pick_named(part, user_input)
            if named and len(named[2].devices) == 1:         # "… and the floor lamp": one device, by our resolver
                dev = named[2].devices[0]
                st = self.hass.states.get(dev.entity_id)
                if not (named[0] == "off" and is_infrastructure(dev.entity_id, st.name if st else "")):
                    steps.append((part, ("named", named)))
                    continue
            if i == 0:
                return None                                  # not a list of commands ("who are hall and oates")
            return f"I didn't do any of that, because I didn't understand: {part}."
        spoken: list[str] = []
        acked: list[str | None] = []                         # each part in the chosen style; None: keep "Okay."
        for part, step in steps:
            part_input = native.with_text(user_input, part)
            response = None
            if isinstance(step, native.Found):
                speech, response = await native.async_run_response(self.hass, step, part_input, chat_log)
            elif isinstance(step, tuple) and step[0] == "named":
                reply = await self._resolve_named(part, part_input)
                speech = reply[0] if reply and not reply[1] else None
            else:
                speech = await skills.async_handle(step, part, part_input)
            if speech is None:                               # checked, but Home Assistant didn't do it
                done = ". ".join(spoken)
                return (done + ". " if done else "") + f"But I couldn't {part}, so I stopped there."
            if speech:
                spoken.append(speech.rstrip("."))
                acked.append(self._ack_native(response, speech) if response is not None else speech)
        style = self._opt(OPT_ACK)
        if style == acks.SHORT and all(a == "Okay." for a in acked):
            return "Okay."
        if style != acks.NATIVE and acked:
            return " ".join((a if a != "Okay." else s.rstrip(".") + ".") for a, s in zip(acked, spoken))
        return ". ".join(spoken) + "." if spoken else "Done."

    # ----------------------------------------------------------- answers
    async def _local(self, text: str) -> str | None:
        place = time_in_place(text)
        if place:
            found = city_zone(place)
            tz = await dt_util.async_get_time_zone(found[1]) if found else None   # reads the zone off the loop
            return (world_clock(place, dt_util.now(), tz) if tz else None) or \
                f"Sorry, I don't know the time zone for {place}."
        return fun_answer(text) or local_answer(text, dt_util.now().date())

    async def _web(self, text: str) -> str:
        key = self._entry.data.get(CONF_API_KEY)
        if not key or not self._opt(OPT_WEB_SEARCH):
            return "Web search is turned off, so I can't look that up."
        store = self._entry.runtime_data.store
        cap = int(self._opt(OPT_MONTHLY_CAP))
        res = await search.answer(
            async_get_clientsession(self.hass), key, text, lambda: store.async_take_slot(cap),
            country=self._opt(OPT_COUNTRY), speak_source=self._opt(OPT_SPEAK_SOURCE))
        if res.get("ok"):
            return res["answer"]
        return FAILURES.get(res.get("reason"), "Sorry, I couldn't reach Brave Search right now.")

    def _ack_native(self, response: intent.IntentResponse, speech: str) -> str:
        """Home Assistant's reply to a plain, fully successful device command, in the chosen style. Anything
        else (an error, an answer, a partial success, a timer) keeps its own words."""
        if (response.response_type != intent.IntentResponseType.ACTION_DONE or not response.intent
                or response.intent.intent_type not in acks.ACTION_INTENTS or response.failed_results
                or not response.matched_states):
            return speech
        targets = response.success_results or []
        area = next((t.name for t in targets if t.type == intent.IntentResponseTargetType.AREA), None)
        floor = next((t.name for t in targets if t.type == intent.IntentResponseTargetType.FLOOR), None)
        done = acks.Done(response.intent.intent_type,
                         [(st.entity_id, st.name) for st in response.matched_states], area, floor)
        protected = self._protected()
        sensitive = any(is_sensitive(st.entity_id, st.attributes.get("device_class"), protected)
                        for st in response.matched_states)
        return acks.acknowledge(self._opt(OPT_ACK), done, speech, sensitive=sensitive)

    def _ack_own(self, speech: str, is_error: bool, follow_up: bool) -> str:
        """Our own plain device command, every device call through: "Okay." when short is chosen."""
        acts = ACTS.get()
        if (self._opt(OPT_ACK) == acks.SHORT and not is_error and not follow_up and HANDLED.get() in OWN_DEVICE_INTENTS
                and acts and all(acts)):
            return "Okay."
        return speech

    def _devices(self, exposed_only: bool = True) -> list[resolve.Device]:
        """Switchable devices (exposed to Assist, unless asked for all), with their names, aliases, room and kind."""
        skills = self._entry.runtime_data.skills
        ents = er.async_get(self.hass)
        out = []
        for st in self.hass.states.async_all(("light", "switch", "fan", "media_player")):
            if exposed_only and not async_should_expose(self.hass, conversation.DOMAIN, st.entity_id):
                continue
            reg = ents.async_get(st.entity_id)
            names = {st.name.lower(), *(a.lower() for a in (reg.aliases if reg else ()) if isinstance(a, str))}
            kind = {"fan": "fan"}.get(st.domain) or ("tv" if st.attributes.get("device_class") == "tv" else
                                                      "speaker" if st.domain == "media_player" else
                                                      "plug" if st.attributes.get("device_class") == "outlet" else None)
            out.append(resolve.Device(st.entity_id, frozenset(names), skills._entity_area(st.entity_id), kind))
        return out

    def _places(self) -> dict[str, list[str]]:
        return {name: ids for name, (ids, _say) in self._entry.runtime_data.skills.places().items()}

    def _pick_named(self, text: str, user_input) -> tuple[str, str, resolve.Resolution] | None:
        """(on/off, the name said, the device(s) it means) for "turn off the lamp (in the bedroom)", or None when
        Home Assistant should decide (a room, nothing found, doors and locks: their own rules)."""
        found = on_off_name(text) or on_off_name(tidy(text))
        if not found:
            return None
        onoff, phrase = found
        here = native.satellite_area(self.hass, user_input)
        picked = resolve.resolve(phrase, self._devices(), self._places(), here.id if here else None)
        if not picked.devices:
            # it exists but is hidden from Assist: say so. Never for something hidden on purpose (doors and locks
            # behind a passphrase, the protected guest mode switch) or this integration's own entities.
            own = {e.entity_id for e in er.async_entries_for_config_entry(er.async_get(self.hass), self._entry.entry_id)}
            off_limits = set(self._protected()) | own
            hidden = resolve.resolve(phrase, [d for d in self._devices(exposed_only=False) if d.entity_id not in off_limits],
                                     self._places(), here.id if here else None)
            if len(hidden.devices) == 1:                     # it exists, but isn't exposed to Assist
                return onoff, phrase, resolve.Resolution(hidden.devices, hidden.places, hidden=True)
            return None
        if any(d.entity_id in set(self._protected()) for d in picked.devices):
            return None
        return onoff, phrase, picked

    async def _resolve_named(self, text: str, user_input, ask: bool = True) -> tuple | None:
        """"Turn off the lamp (in the bedroom)": decide the device here rather than leave a name to Home Assistant,
        which reads "lamp" as "the lights in this room". One device: switch it. Several: ask which (kept for M3).
        Nothing certain: Home Assistant decides as before."""
        found = self._pick_named(text, user_input)
        if not found:
            return None
        onoff, phrase, picked = found
        label = self._label

        if picked.hidden:
            note(path="missing")
            return (f"{label(picked.devices[0])[:1].upper()}{label(picked.devices[0])[1:]} isn't available to voice "
                    "commands. To use it by voice, expose it to Assist in Home Assistant's voice settings."), True
        if len(picked.devices) > 1 and (group := self._group_of(picked.devices)):
            picked = resolve.Resolution([group], picked.places)   # the owner's group of exactly these: "the lamps"
        if len(picked.devices) > 1:
            if not ask:
                return None                                  # native first: Home Assistant's own answer stands
            note(path="clarify")
            return self._which(phrase, picked.devices), False
        device = picked.devices[0]
        st = self.hass.states.get(device.entity_id)
        if st is None or st.state == "unavailable":
            note(path="missing")
            return f"{label(device)[:1].upper()}{label(device)[1:]} is unavailable right now, so I couldn't switch it.", True
        if onoff == "off" and is_infrastructure(device.entity_id, st.name if st else ""):
            return INFRA_REPLY, False
        intent_name = "HassTurnOn" if onoff == "on" else "HassTurnOff"
        ok = await self._entry.runtime_data.skills._call(
            "media_player" if device.entity_id.startswith("media_player.") else "homeassistant",
            "turn_on" if onoff == "on" else "turn_off", {"entity_id": device.entity_id}, user_input.context)
        note(path="sentence", intent=intent_name)
        if not ok:
            return f"Sorry, {label(device)} didn't respond.", True
        spoken = label(device).removeprefix("the ")
        return acks.acknowledge(self._opt(OPT_ACK), acks.Done(intent_name, [(device.entity_id, spoken)]),
                                f"Turned {onoff} {label(device)}."), False

    def _label(self, d: resolve.Device) -> str:
        """"the bedroom lamp": the device's name, with its room when the name doesn't already say it."""
        st = self.hass.states.get(d.entity_id)
        name = st.name.lower() if st else d.entity_id
        area = ar.async_get(self.hass).async_get_area(d.area) if d.area else None
        squash = lambda x: x.replace(" ", "")                                         # noqa: E731
        return f"the {area.name.lower()} {name}" if area and squash(area.name.lower()) not in squash(name) \
            else f"the {name}"

    def _which(self, phrase: str, devices: list[resolve.Device]) -> str:
        said = [self._label(d) for d in devices[:4]]
        what = phrase.split(" in ")[0].split(" on ")[0]
        return f"Which {what}, {', '.join(said[:-1])} or {said[-1]}?"

    def _would_ask(self, text: str, user_input) -> str | None:
        """The question "turn off the lamp" would get ("Which lamp, …?"), without doing anything, or None."""
        found = self._pick_named(text, user_input)
        if not found or found[2].hidden or len(found[2].devices) < 2 or self._group_of(found[2].devices):
            return None
        return self._which(found[1], found[2].devices)

    def _group_of(self, devices: list[resolve.Device]) -> resolve.Device | None:
        """A light or switch group exposed to Assist whose members are exactly these devices, as one device."""
        wanted = {d.entity_id for d in devices}
        for st in self.hass.states.async_all(("light", "switch")):
            members = st.attributes.get("entity_id")
            if (isinstance(members, (list, tuple)) and set(members) == wanted
                    and async_should_expose(self.hass, conversation.DOMAIN, st.entity_id)):
                return resolve.Device(st.entity_id, frozenset({st.name.lower()}), devices[0].area, devices[0].kind)
        return None

    def _missing_here(self, text: str) -> str | None:
        """"There's no TV set up yet." when a request is about a kind of device, or a room, this home doesn't
        have: better than "Sorry, I didn't catch that" after a clear request."""
        names = {"lock": "locks or garage doors", "camera": "cameras", "tv": "TV", "climate": "thermostat",
                 "vacuum": "robot vacuum", "calendar": "calendar", "battery": "battery sensors",
                 "outside": "outdoor motion sensors"}
        detected = self._entry.runtime_data.store.detected
        have = {
            "lock": bool(detected.get("protected")), "camera": bool(detected.get("cameras")),
            "tv": bool(detected.get("tvs")), "climate": bool(detected.get("thermostats")),
            "vacuum": bool(self.hass.states.async_entity_ids("vacuum")), "calendar": bool(detected.get("calendars")),
            "battery": bool(detected.get("batteries")), "outside": bool(detected.get("outside_sensors")),
        }
        for kind in device_kinds(text):
            if not have.get(kind, True):
                return self._why_missing(kind, names[kind])
        room = ROOM_WORDS.search(text)
        if room and room.group(0).lower() not in self._places():
            return f"There's no {room.group(0).lower()} in Home Assistant."
        return None

    def _empty_native_answer(self, response: intent.IntentResponse, text: str) -> bool:
        """Home Assistant answered a question with nothing ("Not any" for "who is this song by") while one of our
        own sentences understands it: ours answers instead. Its actions and real answers are always kept."""
        skills = self._entry.runtime_data.skills
        return (response.response_type == intent.IntentResponseType.QUERY_ANSWER and not response.matched_states
                and bool(skills and skills.recognize(text)))

    def _why_missing(self, kind: str, name: str) -> str:
        """Not installed, installed but hidden from Assist, or installed but unavailable: each says what to do."""
        domains = {"lock": ("lock", "cover"), "camera": ("camera",), "tv": ("media_player",), "climate": ("climate",),
                   "vacuum": ("vacuum",), "calendar": ("calendar",)}.get(kind)
        states = [st for st in self.hass.states.async_all(domains)] if domains else []
        if kind == "tv":
            states = [st for st in states if st.attributes.get("device_class") == "tv"]
        if kind == "lock":
            states = [st for st in states if st.domain == "lock" or
                      st.attributes.get("device_class") in ("garage", "door", "gate")]
        if not states:
            return f"There's no {name} set up in Home Assistant yet."
        if all(st.state == "unavailable" for st in states):
            return f"The {name} {'is' if len(states) == 1 else 'are'} unavailable right now."
        if not any(async_should_expose(self.hass, conversation.DOMAIN, st.entity_id) for st in states):
            one = len(states) == 1
            isnt, it = ("isn't", "it") if one else ("aren't", "them")
            return (f"The {name} {isnt} available to voice commands. To use {it} by voice, expose {it} "
                    "to Assist in Home Assistant's voice settings.")
        return f"There's no {name} set up in Home Assistant yet."

    def _guest_on(self) -> bool:
        """Guest mode; True if it can't be read, so what it guards stays refused."""
        try:
            skills = self._entry.runtime_data.skills
            return bool(skills and skills.guest_on())
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Couldn't read guest mode; treating it as on", exc_info=True)
            return True

    def _veto(self, intent_name: str, entities: list[str] | None = None) -> str | None:
        """Why this agent keeps a Home Assistant intent from running, or None to let it run:
        "guest" (guest mode refuses it), "admin" (the protected guest mode switch), "defer" (this agent answers
        it better: room temperature from the room's own sensor rather than a thermostat elsewhere)."""
        if intent_name in NATIVE_GUEST_BLOCKED and self._guest_on():
            return "guest"
        switch = self._guest_switch()
        if switch and entities and switch in entities:
            return "admin"
        if intent_name == "HassClimateGetTemperature":
            return "defer"
        said = _SAID.get()
        if intent_name == "HassGetState" and said and not is_question(said) and command_shaped(said):
            return "defer"                                   # "all lights off" is a command, not "are all lights off?"
        if intent_name in ("HassTurnOff", "HassToggle") and any(
                is_infrastructure(e, (st.name if (st := self.hass.states.get(e)) else "")) for e in entities or []):
            return "infra"
        return None

    def _guest_switch(self) -> str | None:
        """The guest mode switch while it is protected; if that can't be read, the switch anyway."""
        try:
            skills = self._entry.runtime_data.skills
            switch = skills.guest_switch()
            return switch if skills.guest_protected() else None
        except Exception:  # noqa: BLE001
            return f"switch.{DOMAIN}_guest_mode"

    @staticmethod
    def _vetoed_reply(reason: str | None) -> str:
        if reason == "infra":
            return INFRA_REPLY
        return GUEST_REPLY if reason == "guest" else GUEST_ADMIN_ONLY

    def _protected(self) -> list[str]:
        """Protected doors, and the guest mode switch while protected: never by near-miss or in a list."""
        out: list[str] = []
        try:
            out = list(self._entry.runtime_data.skills.protected_doors())
        except Exception:  # noqa: BLE001
            pass
        if switch := self._guest_switch():
            out.append(switch)
        return out

    async def _native_loose(self, user_input: conversation.ConversationInput,
                            chat_log: conversation.ChatLog) -> tuple[tuple | None, native.Understood | None]:
        """Home Assistant's gazetteer matcher: near-miss names and lists it understands. Read first, without
        acting; guest mode and sensitive devices are checked; only then does Home Assistant's agent do it.
        ((reply, is_error) or None, what the matcher read or None)."""
        try:
            seen = await native.async_understand(self.hass, user_input, chat_log.conversation_id)
        except native.Unavailable:
            _LOGGER.debug("Gazetteer matcher unavailable; skipping it", exc_info=True)
            return None, None
        if not seen.accepted or not seen.frames:
            return None, seen
        if self._guest_on() and any(name in NATIVE_GUEST_BLOCKED for name, _ in seen.frames):
            note(path="native_loose")
            return (GUEST_REPLY, False), seen
        protected = self._protected()
        for name, entities in seen.frames:
            if name in NATIVE_QUERIES:
                continue                                     # asking about a lock is fine
            for eid in entities:
                state = self.hass.states.get(eid)
                if is_sensitive(eid, state.attributes.get("device_class") if state else None, protected):
                    note(path="refused", intent=name)
                    label = seen.names.get(eid) or (state.name if state else eid)
                    return (f"To be safe, I didn't touch the {label}. Doors, locks and alarms need a plain "
                            f"request with their exact name.", True), seen
        response = await native.async_full(self.hass, user_input, chat_log.conversation_id)
        if response is None or response.response_type == intent.IntentResponseType.ERROR:
            return None, seen                                # its exact-wording matcher answered first, with an error
        note(path="native_loose", intent=seen.frames[0][0])
        return (response, False), seen

    async def _explain(self, text: str, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog,
                       delegated: native.Delegated | None, seen: native.Understood | None) -> tuple | None:
        """Home Assistant's own reason when it understood the request but couldn't pick the device ("there are
        multiple devices called Lamp", "Network rack is not exposed" is not one: that wasn't understood), or
        when its matcher found it ambiguous. None when it has nothing useful to add."""
        if delegated is None:                                # native first: the pipeline tried already
            skills = self._entry.runtime_data.skills
            delegated = await native.async_delegate(self.hass, user_input, chat_log, self._veto)
            if delegated.reason == "later":                  # "… in 5 minutes": checked now, run later by Home Assistant
                if not skills or await skills.check_command(delegated.later, user_input) == "sensitive":
                    note(path="refused", intent=delegated.vetoed)
                    return SCHEDULE_REFUSED, False
                if question := self._would_ask(delegated.later, user_input):
                    note(path="clarify")                     # asked now: nobody is there to answer later
                    return question, False
                delegated = await native.async_delegate(self.hass, user_input, chat_log, self._veto, hold_later=False)
            if delegated.vetoed and delegated.reason != "defer":
                return self._vetoed_reply(delegated.reason), False
            if delegated.response is not None:               # "prefer handling commands locally" is off
                note(path="native", intent=delegated.recognized)
                return delegated.response, False
        if delegated.declined_match:
            response = await native.async_full(self.hass, user_input, chat_log.conversation_id)
            if response is not None and response.response_type == intent.IntentResponseType.ERROR and \
                    response.error_code in USEFUL_NATIVE_ERRORS:
                note(path="explained", intent=delegated.recognized)
                return response, True
        if seen and seen.rejection == "ambiguous" and seen.response and not is_question(text):
            note(path="explained")
            return seen.response, True
        return None

    async def _respond(self, text: str, user_input: conversation.ConversationInput,
                       chat_log: conversation.ChatLog) -> tuple[str | intent.IntentResponse, bool]:
        """(speech, is_error), or Home Assistant's own response when it handled or explained the sentence.

        Assistant first, nothing is handed to Home Assistant once this agent has acted, a passphrase may be
        involved, or guest mode can't be read for an intent it guards. Reading whether an alarm rings is
        allowed to fail (the alarm then rings on, as with native first); everything that acts is not retried."""
        heard = self._entry.runtime_data.heard
        skills = self._entry.runtime_data.skills
        first = self._opt(OPT_ASSISTANT_FIRST)
        _SAID.set(text)
        if first:
            try:
                ringing_here = bool(skills and skills.ringing_applies(text, user_input))
            except Exception:  # noqa: BLE001 - a fault here mustn't stop Home Assistant's commands
                _LOGGER.exception("Couldn't check for a ringing alarm")
                ringing_here = False
        ringing = await skills.ringing_reply(text, user_input) if skills and (not first or ringing_here) else None
        if ringing:                                          # an alarm is going off on this speaker
            note(path="ringing")
            return ringing, False
        if skills and skills.has_pending(user_input):        # the answer to "What's the passphrase?"
            note(path="passphrase", secret=True)
            return await skills.answer_pending(text, user_input), False     # never kept in history
        if is_what_did_you_hear(text):
            note(path="heard")
            if skills and skills.guest_on():
                return GUEST_REPLY, False
            return (f'I heard: "{heard[-1]}".' if heard else "I haven't heard anything else yet."), False
        command, phrase = split_oneshot(text)
        if phrase is not None:
            note(secret=True)
        heard.append(f"{command}, passphrase (not repeated)" if phrase is not None else text)
        delegated = None
        if phrase is None and (pick := await self._resolve_named(text, user_input, ask=first)):
            return pick                                      # "turn off the lamp" with no lamp in this room
        if first and phrase is None and general_knowledge(text):      # "who is queen" isn't a device question
            delegated = native.Delegated()
        elif first and phrase is None:
            # a one-shot passphrase is never handed over
            delegated = await native.async_delegate(self.hass, user_input, chat_log, self._veto)
            if delegated.reason == "later":                  # "… in 5 minutes": checked now, run later by Home Assistant
                if not skills or await skills.check_command(delegated.later, user_input) == "sensitive":
                    note(path="refused", intent=delegated.vetoed)
                    return SCHEDULE_REFUSED, False
                if question := self._would_ask(delegated.later, user_input):
                    note(path="clarify")                     # asked now: nobody is there to answer later
                    return question, False
                delegated = await native.async_delegate(self.hass, user_input, chat_log, self._veto, hold_later=False)
            if delegated.vetoed and delegated.reason != "defer":
                note(path="native", intent=delegated.vetoed)
                return self._vetoed_reply(delegated.reason), False
            no_target = delegated.declined_match or (
                delegated.response is not None and delegated.response.response_type == intent.IntentResponseType.ERROR
                and delegated.response.error_code == intent.IntentResponseErrorCode.NO_VALID_TARGETS)
            if no_target and skills and (done := await skills.music_control(delegated.recognized or "", text, user_input)):
                note(path="sentence", intent=delegated.recognized)   # "pause" with the music player in no room
                return done, False
            if delegated.response is not None and not self._empty_native_answer(delegated.response, text):
                note(path="native", intent=delegated.recognized)
                return delegated.response, False
        match = skills.recognize(text) if skills else None
        if not match and (query := explicit_lookup(text)) and not about_the_house(query):
            note(path="web")                                 # asked for the web on purpose: "look up tylenol"
            return await self._web(query), False
        if match:                                            # the integration's own sentences
            note(path="sentence")
            return await skills.async_handle(match, text, user_input), False
        if self._opt(OPT_COMPOUND):
            done = await self._compound(text, user_input, chat_log)
            if done:
                note(path="compound")
                return done, False
        local = await self._local(text)
        if local:
            note(path="local")
            return local, False
        tidied = tidy(text)
        if tidied.lower() != text.lower().strip(" .!?") and command_shaped(text):     # "um could you turn on the kitchen light please"
            tidied_input = native.with_text(user_input, tidied)
            try:
                found = await native.async_check(self.hass, tidied_input, chat_log)
            except native.Unavailable:
                found = None
            speech = await native.async_run(self.hass, found, tidied_input, chat_log) if found else None
            if speech is not None:
                note(path="tidied")
                return speech, False
        if phrase is None:
            loose, seen = await self._native_loose(user_input, chat_log) if command_shaped(text) else (None, None)
            if loose:
                return loose
            explained = await self._explain(text, user_input, chat_log, delegated, seen)
            if explained:
                return explained
        if (missing := self._missing_here(text)) and (command_shaped(text) or is_question(text)):
            note(path="missing")                             # "turn off the tv" in a home with no TV: say so
            return missing, False
        loose = skills.recognize_loosely(text) if skills else None
        if loose and not keyword_may_act(loose.intent, text):
            loose = None                                     # a loose reading never switches a device on a guess
        if loose:                                            # broken grammar: "for tomorrow alarm delete"
            note(path="keywords")
            return await skills.async_handle(loose, text, user_input), False
        if self._opt(OPT_QUESTION_GUARD) and not is_question(text):
            note(path="guard")
            return DIDNT_CATCH, True
        if looks_like_command(text, self._home_names()):
            note(path="command")
            return NOT_UNDERSTOOD, True
        note(path="web")
        return await self._web(text), False

    async def _async_handle_message(self, user_input: conversation.ConversationInput,
                                    chat_log: conversation.ChatLog) -> conversation.ConversationResult:
        text = re.sub(r"\s+", " ", user_input.text or "").strip()
        response = intent.IntentResponse(language=user_input.language)
        skills = self._entry.runtime_data.skills
        diag = getattr(self._entry.runtime_data, "diag", None)
        token = diag.begin(user_input) if diag else None
        ACTS.set([])
        HANDLED.set(None)
        if skills:
            skills.followup = False
        trainer = self._entry.runtime_data.trainer
        training = await trainer.async_handle(text, user_input, chat_log.conversation_id, skills) \
            if trainer and skills else None
        if training:                                        # voice training: never run as a command
            note(path="training", secret=True)          # what's said in training isn't a request
            speech, is_error = training[0], False
            skills.followup = training[1]
        elif not text and skills and skills.has_pending(user_input):
            note(path="passphrase", secret=True)
            speech, is_error = await skills.answer_pending("", user_input), False
        else:
            if not text:
                note(path="empty")
            speech, is_error = await self._respond(text, user_input, chat_log) if text else (DIDNT_CATCH, True)
        follow_up = bool(skills and skills.followup)
        if isinstance(speech, intent.IntentResponse):       # Home Assistant's own, kept whole
            response = speech
            speech = response.speech.get("plain", {}).get("speech", "")
            is_error = response.response_type == intent.IntentResponseType.ERROR
            if not is_error and (acked := self._ack_native(response, speech)) != speech:
                speech = acked
                response.async_set_speech(speech)
        elif is_error:
            response.async_set_error(intent.IntentResponseErrorCode.NO_INTENT_MATCH, speech)
        else:
            speech = self._ack_own(speech, is_error, follow_up)
            response.async_set_speech(speech)
        last = chat_log.content[-1] if chat_log.content else None
        if not (last and last.role == "assistant" and last.content == speech):   # Home Assistant's agent may have
            chat_log.async_add_assistant_content_without_tools(                  # logged this answer already
                conversation.AssistantContent(agent_id=self.entity_id, content=speech))
        if diag:
            diag.finish(token, heard=text, said=speech, is_error=is_error, follow_up=follow_up,
                        conversation_id=chat_log.conversation_id)
        return conversation.ConversationResult(response=response, conversation_id=chat_log.conversation_id,
                                               continue_conversation=follow_up)
