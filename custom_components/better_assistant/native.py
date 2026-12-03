"""Home Assistant's own commands, reached from inside this agent.

Running and checking go through the conversation integration's public functions:
`conversation.async_handle_intents` (strict: exposed entities, exact wording, the same fast path an Assist
pipeline uses for "prefer handling commands locally") and `conversation.async_handle_sentence_triggers`.

Checking without running ("would Home Assistant do this?") is what makes a list of commands safe: every part
is checked before any part runs. The intent check passes a filter to `async_handle_intents` that records the
recognized intent and declines it, so nothing is executed and nothing is written to the chat log. Sentence
triggers have no public dry run, so that one check reads the default agent (private) and is guarded: if it
or anything else here can't answer, `Unavailable` is raised and the caller must run nothing.

Upstream (Home Assistant 2026.11.3):
  homeassistant/components/conversation/__init__.py  async_handle_intents, async_handle_sentence_triggers
  homeassistant/components/conversation/default_agent.py  DefaultAgent.async_handle_intents (strict only,
      match errors become None), async_recognize_sentence_trigger
  homeassistant/helpers/intent.py  async_match_targets, MatchTargetsConstraints (exposure is enforced here)
Before about 2026.1 the two public functions took no chat log (2025.11: `async_handle_intents(hass,
user_input, *, intent_filter)`); `_call` passes it only where it is accepted.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import inspect
import logging
from typing import Any

from homeassistant.components import conversation
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent

_LOGGER = logging.getLogger(__name__)

TRIGGER = "trigger"
INTENT = "intent"


class Unavailable(Exception):
    """Home Assistant couldn't say whether it would run a sentence. Treat as "no": run nothing."""


@dataclass
class Found:
    kind: str                      # TRIGGER or INTENT
    intent: str | None = None      # the intent's name, for INTENT


async def _call(func, hass: HomeAssistant, user_input, chat_log, **kwargs):
    """Call a conversation function with the chat log if this Home Assistant version takes one."""
    try:
        takes_log = "chat_log" in inspect.signature(func).parameters
    except (TypeError, ValueError):
        takes_log = True
    if takes_log:
        return await func(hass, user_input, chat_log, **kwargs)
    return await func(hass, user_input, **kwargs)


def with_text(user_input: conversation.ConversationInput, text: str) -> conversation.ConversationInput:
    return replace(user_input, text=text)


async def async_check(hass: HomeAssistant, user_input: conversation.ConversationInput,
                      chat_log: conversation.ChatLog) -> Found | None:
    """Would Home Assistant run this sentence? Found, None for no, or raises Unavailable. Runs nothing."""
    try:
        from homeassistant.components.conversation.agent_manager import get_agent_manager  # noqa: PLC0415
        agent = get_agent_manager(hass).default_agent
        if await agent.async_recognize_sentence_trigger(user_input) is not None:
            return Found(TRIGGER)
    except Exception as err:  # noqa: BLE001 - a private part of Home Assistant moved
        raise Unavailable("sentence trigger check") from err
    seen: list[Any] = []

    def decline(result) -> bool:
        seen.append(result)
        return True                                          # True means "don't handle": nothing runs

    try:
        await _call(conversation.async_handle_intents, hass, user_input, chat_log, intent_filter=decline)
    except Exception as err:  # noqa: BLE001
        raise Unavailable("intent check") from err
    if not seen:
        return None
    result = seen[0]
    if getattr(result, "unmatched_entities", None):
        return None
    if not _targets_exist(hass, result):
        return None
    return Found(INTENT, result.intent.name)


def _targets_exist(hass: HomeAssistant, result) -> bool:
    """For a command naming a device, area or floor: is there an exposed device it applies to?
    Recognition alone accepts "turn on the garage lights" in a house with no garage lights."""
    slots = {name: ent.value for name, ent in result.entities.items()}
    if not any(k in slots for k in ("name", "area", "floor")):
        return True                                          # no target to look up (a timer, a list, ...)
    name = slots.get("name")
    domains = slots.get("domain")
    classes = slots.get("device_class")
    try:
        constraints = intent.MatchTargetsConstraints(
            name=None if name == "all" else name, area_name=slots.get("area"), floor_name=slots.get("floor"),
            domains={domains} if isinstance(domains, str) else (set(domains) if domains else None),
            device_classes={classes} if isinstance(classes, str) else (set(classes) if classes else None),
            assistant=conversation.DOMAIN, allow_duplicate_names=True)
        return intent.async_match_targets(hass, constraints).is_match
    except Exception as err:  # noqa: BLE001
        raise Unavailable("target check") from err


async def async_delegate(hass: HomeAssistant, user_input: conversation.ConversationInput,
                         chat_log: conversation.ChatLog, veto) -> tuple[intent.IntentResponse | None, str | None]:
    """Hand a whole sentence to Home Assistant's own commands (the "prefer handling commands locally" fast
    path, run from here instead of from the pipeline). `veto(intent_name)` may refuse an intent before it
    runs. (Home Assistant's response, or None if it didn't take the sentence; the vetoed intent's name.)"""
    vetoed: list[str] = []

    def check(result) -> bool:
        if veto(result.intent.name):
            vetoed.append(result.intent.name)
            return True
        return False

    response = await _call(conversation.async_handle_intents, hass, user_input, chat_log, intent_filter=check)
    return response, (vetoed[0] if vetoed else None)


async def async_run(hass: HomeAssistant, found: Found, user_input: conversation.ConversationInput,
                    chat_log: conversation.ChatLog) -> str | None:
    """Run what async_check found. Speech, or None if Home Assistant didn't do it after all."""
    if found.kind == TRIGGER:
        return await _call(conversation.async_handle_sentence_triggers, hass, user_input, chat_log)
    response = await _call(conversation.async_handle_intents, hass, user_input, chat_log)
    if response is None or response.response_type == intent.IntentResponseType.ERROR:
        return None
    return (response.speech or {}).get("plain", {}).get("speech", "") or "Done."
