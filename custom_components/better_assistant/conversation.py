"""Conversation agent. Pipeline for each sentence that reaches it:

  "what did you hear" -> own sentences (reminders, alarms, notes, messages, stopwatch, timer
  wordings; matched with hassil) -> compound commands -> local answers -> question / command guards -> web search

Use it as the agent of an Assist pipeline with "prefer handling commands locally" on, so Home
Assistant's own commands run first and only the leftovers come here."""
from __future__ import annotations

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
    CONF_API_KEY,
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
from .core.guards import is_question, looks_like_command, plan_compound
from .core.normalize import tidy
from .core.router import local_answer
from .core.security import split_oneshot
from .house import GUEST_REPLY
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
    "NightOff", "NightOn", "NoteAdd", "ReminderAdd", "RoomOff", "RoomOn", "StopwatchStart", "StopwatchStop",
    "TvApp", "TvSource",
})
# Home Assistant's own intents that guest mode refuses, like ours for notes and lists.
NATIVE_GUEST_BLOCKED = frozenset({"HassListAddItem", "HassListCompleteItem", "HassListRemoveItem",
                                  "HassShoppingListAddItem", "HassShoppingListCompleteItem"})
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
        plan = plan_compound(text, self._home_names(), int(self._opt(OPT_MAX_PARTS)))
        if not plan:
            return None
        skills = self._entry.runtime_data.skills
        steps: list[tuple[str, object]] = []
        for i, part in enumerate(plan):
            try:
                found = await native.async_check(self.hass, native.with_text(user_input, part), chat_log)
            except native.Unavailable:
                _LOGGER.debug("Can't check %r, so none of %r runs", part, text, exc_info=True)
                return None
            if found:
                steps.append((part, found))
                continue
            own = skills.recognize(part) if skills else None
            if own and own.intent in COMPOUND_SKILLS and not skills.guest_blocks(own.intent):
                steps.append((part, own))
                continue
            if i == 0:
                return None                                  # not a list of commands ("who are hall and oates")
            return f"I didn't do any of that, because I didn't understand: {part}."
        spoken: list[str] = []
        for part, step in steps:
            part_input = native.with_text(user_input, part)
            if isinstance(step, native.Found):
                speech = await native.async_run(self.hass, step, part_input, chat_log)
            else:
                speech = await skills.async_handle(step, part, part_input)
            if speech is None:                               # checked, but Home Assistant didn't do it
                done = ". ".join(spoken)
                return (done + ". " if done else "") + f"But I couldn't {part}, so I stopped there."
            if speech:
                spoken.append(speech.rstrip("."))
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

    def _veto(self, intent_name: str) -> bool:
        """Home Assistant intents this agent refuses to hand over (guest mode). If guest mode can't be read,
        refuse the guarded ones."""
        if intent_name not in NATIVE_GUEST_BLOCKED:
            return False
        try:
            return self._entry.runtime_data.skills.guest_on()
        except Exception:  # noqa: BLE001
            return True

    async def _respond(self, text: str, user_input: conversation.ConversationInput,
                       chat_log: conversation.ChatLog) -> tuple[str | intent.IntentResponse, bool]:
        """(speech, is_error), or Home Assistant's own response when it handled the sentence."""
        heard = self._entry.runtime_data.heard
        skills = self._entry.runtime_data.skills
        ringing = await skills.ringing_reply(text, user_input) if skills else None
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
        if self._opt(OPT_ASSISTANT_FIRST) and phrase is None:  # a passphrase never leaves this agent
            native_response, vetoed = await native.async_delegate(self.hass, user_input, chat_log, self._veto)
            if vetoed:
                note(path="native", intent=vetoed)
                return GUEST_REPLY, False
            if native_response is not None:
                note(path="native", intent=native_response.intent.intent_type if native_response.intent else None)
                return native_response, False
        match = skills.recognize(text) if skills else None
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
        if tidied.lower() != text.lower().strip(" .!?"):     # "um could you turn on the kitchen light please"
            tidied_input = native.with_text(user_input, tidied)
            try:
                found = await native.async_check(self.hass, tidied_input, chat_log)
            except native.Unavailable:
                found = None
            speech = await native.async_run(self.hass, found, tidied_input, chat_log) if found else None
            if speech is not None:
                note(path="tidied")
                return speech, False
        loose = skills.recognize_loosely(text) if skills else None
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
            try:
                speech, is_error = await self._respond(text, user_input, chat_log) if text else (DIDNT_CATCH, True)
            except Exception:
                if not self._opt(OPT_ASSISTANT_FIRST):
                    raise
                # With every sentence coming here first, a fault of ours mustn't take Home Assistant's own
                # commands down with it. (The sentence isn't logged: it may hold a passphrase.)
                _LOGGER.exception("Better Assistant failed on a request; handing it to Home Assistant")
                native_response, vetoed = await native.async_delegate(self.hass, user_input, chat_log, self._veto)
                speech, is_error = (native_response, False) if native_response and not vetoed \
                    else ("Sorry, something went wrong.", True)
        if isinstance(speech, intent.IntentResponse):       # Home Assistant's own, kept whole
            response = speech
            speech = response.speech.get("plain", {}).get("speech", "")
        elif is_error:
            response.async_set_error(intent.IntentResponseErrorCode.NO_INTENT_MATCH, speech)
        else:
            response.async_set_speech(speech)
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=self.entity_id, content=speech))
        follow_up = bool(skills and skills.followup)
        if diag:
            diag.finish(token, heard=text, said=speech, is_error=is_error, follow_up=follow_up,
                        conversation_id=chat_log.conversation_id)
        return conversation.ConversationResult(response=response, conversation_id=chat_log.conversation_id,
                                               continue_conversation=follow_up)
