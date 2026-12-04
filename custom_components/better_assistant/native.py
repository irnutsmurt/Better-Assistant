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
Near-miss names and lists ("switch off the kichen lights", "turn on the kitchen lights and the hallway light")
come from Home Assistant 2026.11's gazetteer matcher, which only runs when its own agent answers by itself
(conversation/gazetteer.py, module docstring). `async_understand` reads what it would do without doing it
(private: `DefaultAgent._gazetteer.async_interpret`, guarded; if it moves, the step is skipped), so that guest
mode and sensitive devices can be checked first; `async_full` then lets Home Assistant's own agent do it.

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
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er, intent

_LOGGER = logging.getLogger(__name__)

TRIGGER = "trigger"
INTENT = "intent"


class Unavailable(Exception):
    """Home Assistant couldn't say whether it would run a sentence. Treat as "no": run nothing."""


@dataclass
class Found:
    kind: str                      # TRIGGER or INTENT
    intent: str | None = None      # the intent's name, for INTENT
    entities: tuple[str, ...] = () # what it would act on, for INTENT (empty when it names no device)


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
    entities = _targets(hass, result)
    if entities is None:
        return None
    return Found(INTENT, result.intent.name, tuple(entities))


def _targets(hass: HomeAssistant, result) -> list[str] | None:
    """For a command naming a device, area or floor: the exposed devices it applies to, or None if there are
    none (recognition alone accepts "turn on the garage lights" in a house with no garage lights). An empty
    list for commands that name no device (a timer, a list)."""
    slots = {name: ent.value for name, ent in result.entities.items()}
    if not any(k in slots for k in ("name", "area", "floor")):
        return []
    name = slots.get("name")
    domains = slots.get("domain")
    classes = slots.get("device_class")
    try:
        constraints = intent.MatchTargetsConstraints(
            name=None if name == "all" else name, area_name=slots.get("area"), floor_name=slots.get("floor"),
            domains={domains} if isinstance(domains, str) else (set(domains) if domains else None),
            device_classes={classes} if isinstance(classes, str) else (set(classes) if classes else None),
            assistant=conversation.DOMAIN, allow_duplicate_names=True)
        match = intent.async_match_targets(hass, constraints)
    except Exception as err:  # noqa: BLE001
        raise Unavailable("target check") from err
    return [state.entity_id for state in match.states] if match.is_match else None


async def async_delegate(hass: HomeAssistant, user_input: conversation.ConversationInput,
                         chat_log: conversation.ChatLog, veto, hold_later: bool = True) -> Delegated:
    """Hand a whole sentence to Home Assistant's own commands (the "prefer handling commands locally" fast
    path, run from here instead of from the pipeline). `veto(intent_name, entities)` may refuse an intent
    before it runs; entities are what it would act on. If those can't be worked out, it is refused.
    A command for later ("unlock the front door in 5 minutes") is held back with reason "later" and the command
    in `later`, to be checked first: Home Assistant runs it later with no one there to hear it."""
    out = Delegated()

    def check(result) -> bool:
        out.recognized = result.intent.name
        command = result.entities.get("conversation_command")
        if hold_later and result.intent.name == "HassStartTimer" and command is not None:
            out.vetoed, out.reason, out.later = result.intent.name, "later", str(command.value).strip()
            return True
        try:
            entities = _targets(hass, result) or []
        except Unavailable:
            out.vetoed, out.reason = result.intent.name, "unknown"
            return True
        if reason := veto(result.intent.name, entities):
            out.vetoed, out.reason = result.intent.name, reason
            return True
        return False

    out.response = await _call(conversation.async_handle_intents, hass, user_input, chat_log, intent_filter=check)
    return out


@dataclass
class Delegated:
    response: intent.IntentResponse | None = None    # Home Assistant handled it (or failed while acting)
    recognized: str | None = None                     # the intent its strict matcher found, if any
    vetoed: str | None = None                         # refused by the veto before it ran
    reason: str | None = None                         # why: "guest", "admin", "defer" (ours answers better), …
    later: str | None = None                          # the command held back for later (reason "later")

    @property
    def declined_match(self) -> bool:
        """Recognized with exact wording but not done: the device or room didn't fit (several called "lamp",
        none in that room). Home Assistant's own agent explains these well; see async_full."""
        return self.response is None and self.recognized is not None and self.vetoed is None


@dataclass
class Understood:
    """What the gazetteer matcher would do with a sentence, read without doing it."""
    accepted: bool
    frames: list[tuple[str, list[str]]]               # (intent, entities it would act on), in order
    names: dict[str, str]                             # entity_id -> the name it was matched as
    rejection: str | None = None                      # e.g. "ambiguous"
    response: str | None = None                       # its own wording for a refusal


def satellite_area(hass: HomeAssistant, user_input: conversation.ConversationInput) -> ar.AreaEntry | None:
    """The room of the speaker being talked to (registries only)."""
    area_id = None
    sat = getattr(user_input, "satellite_id", None)
    entry = er.async_get(hass).async_get(sat) if sat else None
    device_id = (entry.device_id if entry else None) or user_input.device_id
    if entry and entry.area_id:
        area_id = entry.area_id
    elif device_id and (device := dr.async_get(hass).async_get(device_id)):
        area_id = device.area_id
    return ar.async_get(hass).async_get_area(area_id) if area_id else None


async def async_understand(hass: HomeAssistant, user_input: conversation.ConversationInput,
                           conversation_id: str) -> Understood:
    """Read the sentence with Home Assistant's gazetteer matcher. Acts on nothing. Raises Unavailable."""
    try:
        from homeassistant.components.conversation.agent_manager import get_agent_manager  # noqa: PLC0415
        gazetteer = get_agent_manager(hass).default_agent._gazetteer  # noqa: SLF001 - no public dry run
        if not gazetteer.supports(user_input.language or hass.config.language):
            raise Unavailable("language")
        matcher, found = await gazetteer.async_interpret(user_input.text, conversation_id,
                                                         satellite_area(hass, user_input))
        frames: list[tuple[str, list[str]]] = []
        names: dict[str, str] = {}
        for frame in found.frames if found.accepted else ():
            frames.append((frame.intent, _frame_entities(hass, dict(frame.slots))))
            if isinstance(name := frame.slots.get("name"), str) and "." in name:
                names[name] = matcher.display_name("name", name)
        return Understood(bool(found.accepted), frames, names, found.rejection_code, found.response)
    except Unavailable:
        raise
    except Exception as err:  # noqa: BLE001 - a private part of Home Assistant moved
        raise Unavailable("gazetteer") from err


def _frame_entities(hass: HomeAssistant, slots: dict[str, Any]) -> list[str]:
    """Entities a frame would act on: its named entity, or what its room/floor and kind select."""
    name = slots.get("name")
    if isinstance(name, str) and "." in name:
        return [name]
    domain, device_class = slots.get("domain"), slots.get("device_class")
    constraints = intent.MatchTargetsConstraints(
        area_name=slots.get("area"), floor_name=slots.get("floor"),
        domains={domain} if isinstance(domain, str) else (set(domain) if domain else None),
        device_classes={device_class} if isinstance(device_class, str) else (set(device_class) if device_class else None),
        assistant=conversation.DOMAIN, allow_duplicate_names=True)
    if not constraints.has_constraints:
        return []
    return [state.entity_id for state in intent.async_match_targets(hass, constraints).states]


async def async_full(hass: HomeAssistant, user_input: conversation.ConversationInput,
                     conversation_id: str) -> intent.IntentResponse | None:
    """Let Home Assistant's own agent answer by itself (sentence triggers, hassil, then the gazetteer), in this
    conversation. Only call it once async_understand says what that will do, or to get an explanation for a
    sentence its strict matcher recognized and declined. None if Home Assistant's agent failed."""
    try:
        result = await conversation.async_converse(
            hass, user_input.text, conversation_id, user_input.context, user_input.language,
            agent_id=conversation.HOME_ASSISTANT_AGENT, device_id=user_input.device_id,
            satellite_id=getattr(user_input, "satellite_id", None))
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Home Assistant's own agent failed", exc_info=True)
        return None
    return result.response


async def async_run(hass: HomeAssistant, found: Found, user_input: conversation.ConversationInput,
                    chat_log: conversation.ChatLog) -> str | None:
    """Run what async_check found. Speech, or None if Home Assistant didn't do it after all."""
    speech, _response = await async_run_response(hass, found, user_input, chat_log)
    return speech


async def async_run_response(hass: HomeAssistant, found: Found, user_input: conversation.ConversationInput,
                             chat_log: conversation.ChatLog) -> tuple[str | None, intent.IntentResponse | None]:
    """async_run, also returning Home Assistant's response (None for a sentence trigger)."""
    if found.kind == TRIGGER:
        return await _call(conversation.async_handle_sentence_triggers, hass, user_input, chat_log), None
    response = await _call(conversation.async_handle_intents, hass, user_input, chat_log)
    if response is None or response.response_type == intent.IntentResponseType.ERROR:
        return None, None
    return (response.speech or {}).get("plain", {}).get("speech", "") or "Done.", response
