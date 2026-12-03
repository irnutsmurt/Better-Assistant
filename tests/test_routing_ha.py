"""The two ways of routing a spoken sentence (M2), through a real Assist pipeline:

  A, native first (today): the pipeline's "prefer handling commands locally" runs Home Assistant's commands,
     and this agent gets only what they don't match.
  B, assistant first (experimental): every sentence comes to this agent, which hands Home Assistant's
     commands back to it through the same public function the pipeline uses.

B has to keep everything Home Assistant does natively. Where the two differ on purpose, the test says so."""
import asyncio

import pytest

pytest.importorskip("homeassistant")

from homeassistant.helpers import intent  # noqa: E402

from house_ha import ARCH_A, ARCH_B, build, pipeline_say, stop  # noqa: E402

BOTH = pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
SAT, DEV = "assist_satellite.kitchen", "kitchen_speaker"


@pytest.fixture
async def h(tmp_path):
    house = await build(tmp_path)
    yield house
    await stop(house)


@BOTH
async def test_native_command_same_result(h, arch):
    out = await pipeline_say(h, "kitchen lights off please", arch)
    # A: Home Assistant answers itself. B: the same command, acknowledged in the default short style.
    assert out["speech"] == ("Turned off the lights" if arch == ARCH_A else "Okay.")
    assert [c[2] for c in h.calls] == [["light.kitchen_ceiling"], ["light.kitchen_under_cabinet"]]
    assert out["processed_locally"] is (arch == ARCH_A)        # B: the pipeline sees our agent answer


@BOTH
async def test_native_timers(h, arch):
    started = []

    def timers(event_type, timer):
        started.append((event_type, timer.seconds))
    from homeassistant.components.intent import async_register_timer_handler
    async_register_timer_handler(h.hass, DEV, timers)
    out = await pipeline_say(h, "set a timer for five minutes", arch, device_id=DEV)
    assert started and started[0][1] == 300, out
    assert "5 minute" in out["speech"] or out["speech"].lower().startswith("timer")


@BOTH
async def test_sentence_triggers_still_win(h, arch):
    from homeassistant.core import CoreState
    from homeassistant.setup import async_setup_component
    h.hass.set_state(CoreState.running)                          # automations attach triggers once running
    assert await async_setup_component(h.hass, "automation", {"automation": [{
        "triggers": {"trigger": "conversation", "command": "movie time"},
        "actions": [{"set_conversation_response": "Enjoy the film"}]}]})
    await h.hass.async_block_till_done()
    out = await pipeline_say(h, "movie time", arch)
    assert out["speech"] == "Enjoy the film" and out["processed_locally"] is True


@BOTH
async def test_unexposed_and_protected_stay_out_of_reach(h, arch):
    await pipeline_say(h, "turn off the network rack", arch)
    await pipeline_say(h, "unlock the front door", arch)
    assert h.calls == []


@BOTH
async def test_conversation_id_is_kept(h, arch):
    out = await pipeline_say(h, "turn on the hallway light", arch, conversation_id="abc123")
    assert out["conversation_id"] == "abc123"


async def test_ringing_alarm_hears_everything_only_when_assistant_first(h):
    """A ringing alarm stops on whatever is said to that speaker. Native first, a sentence Home Assistant
    matches ("never mind", "turn on the hallway light") goes to it instead and the alarm keeps ringing."""
    stopped = []

    async def alarm_stop(slots, ui):
        stopped.append(ui.text)
        return "Alarm off."
    h.skills._h_alarm_stop = alarm_stop
    h.skills.satellite_for = lambda ui: SAT
    h.skills._ring_targets["k"] = [SAT]
    h.skills._ringing["k"] = object()
    await pipeline_say(h, "turn on the hallway light", ARCH_A, satellite_id=SAT)
    assert stopped == [] and h.calls                              # A: the light went on, the alarm rings on
    h.calls.clear()
    out = await pipeline_say(h, "turn on the hallway light", ARCH_B, satellite_id=SAT)
    assert stopped == ["turn on the hallway light"] and out["speech"] == "Alarm off." and h.calls == []
    h.skills._ringing.clear()


async def test_oneshot_passphrase_never_reaches_native_when_assistant_first(h, monkeypatch):
    from homeassistant.components import conversation
    seen = []
    real = conversation.async_handle_intents

    async def spy(hass, user_input, chat_log, **kw):
        seen.append(user_input.text)
        return await real(hass, user_input, chat_log, **kw)
    monkeypatch.setattr(conversation, "async_handle_intents", spy)
    import homeassistant.components.assist_pipeline.default_pipeline as dp
    monkeypatch.setattr(dp.conversation, "async_handle_intents", spy)
    await pipeline_say(h, "open the garage door, passphrase purple monkey", ARCH_A)
    assert any("purple monkey" in s for s in seen)                # A: the pipeline tries Home Assistant first
    seen.clear()
    await pipeline_say(h, "open the garage door, passphrase purple monkey", ARCH_B)
    assert not any("purple monkey" in s for s in seen)


async def _shopping_list(h):
    """A real to-do list entity called Groceries, exposed to Assist. Returns the items it was given."""
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    from homeassistant.components.todo import TodoListEntity, TodoListEntityFeature
    from homeassistant.components.todo.const import DATA_COMPONENT
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(h.hass, "todo", {})
    added = []

    class Groceries(TodoListEntity):
        _attr_name = "Groceries"
        _attr_unique_id = "groceries"
        _attr_supported_features = TodoListEntityFeature.CREATE_TODO_ITEM
        _attr_todo_items = []

        async def async_create_todo_item(self, item):
            added.append(item.summary)
    await h.hass.data[DATA_COMPONENT].async_add_entities([Groceries()])
    async_expose_entity(h.hass, "conversation", "todo.groceries", True)
    await h.hass.async_block_till_done()
    return added


async def test_guest_mode_reaches_native_list_commands_only_when_assistant_first(h):
    added = await _shopping_list(h)
    await h.skills.set_guest(True)
    await pipeline_say(h, "add milk to the groceries list", ARCH_A)
    assert len(added) == 1                                         # A: a guest added to the list
    b = await pipeline_say(h, "add milk to the groceries list", ARCH_B)
    assert b["speech"] == "Sorry, that isn't available while guest mode is on." and len(added) == 1


@BOTH
async def test_two_speakers_at_once_keep_their_own_answers(h, arch):
    """Two requests in flight together: each gets its own result and its own follow-up state."""
    one, two = await asyncio.gather(
        pipeline_say(h, "turn on the hallway light", arch, satellite_id="assist_satellite.a"),
        pipeline_say(h, "what's the bedroom temperature", arch, satellite_id="assist_satellite.b"))
    assert one["speech"] in ("Turned on the light", "Okay.") and two["speech"] == "Bedroom temperature is 19.5 °C"
    assert not one["continue"] and not two["continue"]


async def test_a_fault_reading_the_alarm_doesnt_take_native_commands_down(h):
    def broken(text, user_input):
        raise RuntimeError("bug")
    h.skills.ringing_applies = broken
    out = await pipeline_say(h, "turn on the hallway light", ARCH_B)
    assert out["speech"] == "Okay." and h.calls


async def test_nothing_is_handed_over_after_we_acted(h):
    """An alarm handler that acted and then failed: Home Assistant must not get the sentence as well."""
    acted = []
    h.skills.ringing_applies = lambda text, ui: True

    async def stops_then_fails(text, ui):
        acted.append("alarm stopped")
        raise RuntimeError("bug after acting")
    h.skills.ringing_reply = stops_then_fails
    out = await pipeline_say(h, "turn on the hallway light", ARCH_B, satellite_id=SAT)
    assert acted and h.calls == [] and out.get("error")


async def test_unreadable_pending_passphrase_hands_nothing_over(h):
    def broken(user_input):
        raise RuntimeError("bug")
    h.skills.has_pending = broken
    out = await pipeline_say(h, "turn on the hallway light", ARCH_B)
    assert h.calls == [] and out.get("error")


async def test_unreadable_guest_mode_refuses_guarded_native_commands(h):
    added = await _shopping_list(h)

    def broken():
        raise RuntimeError("bug")
    h.skills.guest_on = broken
    out = await pipeline_say(h, "add milk to the groceries list", ARCH_B)
    assert added == [] and out["speech"] == "Sorry, that isn't available while guest mode is on."


@BOTH
async def test_misheard_name_reaches_home_assistants_own_matcher(h, arch):
    out = await pipeline_say(h, "switch off the kichen lights", arch)
    assert [c[2] for c in h.calls] == [["light.kitchen_ceiling"], ["light.kitchen_under_cabinet"]], out


@BOTH
@pytest.mark.parametrize("text", ["unlock the frunt door", "open the garge door", "could you open the gerage door"])
async def test_near_miss_never_acts_on_doors_and_locks(h, arch, text):
    """Even exposed to Assist with no passphrase, a near-miss reading of a door or lock does nothing."""
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    for eid in ("lock.front_door", "cover.garage_door"):
        async_expose_entity(h.hass, "conversation", eid, True)
    await pipeline_say(h, text, arch)
    assert not [c for c in h.calls if c[1] in ("unlock", "open_cover", "turn_on", "turn_off")]


@BOTH
async def test_ambiguous_name_is_never_guessed(h, arch):
    """Two lamps: native first keeps Home Assistant's own answer; assistant first asks which, like Google."""
    out = await pipeline_say(h, "turn off the lamp", arch)
    assert h.calls == []
    if arch == ARCH_A:
        assert out["speech"] == "Sorry, there are multiple devices called Lamp"
    else:
        assert out["speech"] == "Which lamp, the living room lamp or the bedroom lamp?"


@BOTH
@pytest.mark.parametrize("text", ["what is a kitchen island", "what's the difference between a cat and a dog"])
async def test_questions_dont_get_device_errors(h, arch, text):
    out = await pipeline_say(h, text, arch)
    assert "device called" not in out["speech"] and "Kitchen area" not in out["speech"]


async def test_switch_turns_prefer_local_off_and_puts_it_back(h):
    """The one switch keeps Better Assistant's own voice assistants in step, and restores exactly."""
    from homeassistant.components import assist_pipeline
    from homeassistant.components.assist_pipeline import pipeline as ap
    from homeassistant.helpers import entity_registry as er

    from custom_components.better_assistant.routing import async_apply_routing

    agent = er.async_get(h.hass).async_get_or_create("conversation", "better_assistant", "x").entity_id
    store = h.hass.data[ap.KEY_ASSIST_PIPELINE].pipeline_store
    base = {"conversation_language": "en", "language": "en", "stt_engine": None, "stt_language": None,
            "tts_engine": None, "tts_language": None, "tts_voice": None, "wake_word_entity": None,
            "wake_word_id": None}
    ours = await store.async_create_item({**base, "name": "Ours", "conversation_engine": agent,
                                          "prefer_local_intents": True})
    other = await store.async_create_item({**base, "name": "Other", "conversation_engine": "conversation.home_assistant",
                                           "prefer_local_intents": True})

    def prefer(p):
        return assist_pipeline.async_get_pipeline(h.hass, p.id).prefer_local_intents
    h.entry.options["assistant_first"] = True
    await async_apply_routing(h.hass, h.entry)
    assert prefer(ours) is False and prefer(other) is True
    await async_apply_routing(h.hass, h.entry)                   # idempotent
    h.entry.options["assistant_first"] = False
    await async_apply_routing(h.hass, h.entry)
    assert prefer(ours) is True and h.entry.runtime_data.store.data["routing_saved"] == {}


async def test_switch_during_voice_training_goes_through_what_training_puts_back(h):
    from homeassistant.components.assist_pipeline import pipeline as ap
    from homeassistant.helpers import entity_registry as er

    from custom_components.better_assistant.routing import async_apply_routing

    agent = er.async_get(h.hass).async_get_or_create("conversation", "better_assistant", "x").entity_id
    store = h.hass.data[ap.KEY_ASSIST_PIPELINE].pipeline_store
    p = await store.async_create_item({"conversation_language": "en", "language": "en", "stt_engine": None,
                                       "stt_language": None, "tts_engine": None, "tts_language": None,
                                       "tts_voice": None, "wake_word_entity": None, "wake_word_id": None,
                                       "name": "Ours", "conversation_engine": agent,
                                       "prefer_local_intents": False})
    h.entry.runtime_data.store.data["vt_borrowed"][p.id] = ["stt.x", True]     # training has it, real value on
    h.entry.options["assistant_first"] = True
    await async_apply_routing(h.hass, h.entry)
    assert h.entry.runtime_data.store.data["vt_borrowed"][p.id][1] is False
    h.entry.options["assistant_first"] = False
    await async_apply_routing(h.hass, h.entry)
    assert h.entry.runtime_data.store.data["vt_borrowed"][p.id][1] is True


@BOTH
@pytest.mark.parametrize("text", ["why did the kitchen lights turn off", "did you turn off the tv",
                                  "don't turn off the kitchen lights", "should i turn off the kitchen lights"])
async def test_not_a_request_never_acts(h, arch, text):
    """Home Assistant's gazetteer would act on these; Better Assistant doesn't offer them to it."""
    await pipeline_say(h, text, arch)
    assert h.calls == []


@pytest.mark.parametrize(("style", "text", "said"), [
    ("short", "kitchen lights off please", "Okay."),
    ("descriptive", "kitchen lights off please", "Turning off the kitchen lights."),
    ("native", "kitchen lights off please", "Turned off the lights"),
    ("descriptive", "turn on the hallway light", "Turning on the hallway light."),
    ("short", "turn on the kitchen lights and the hallway light", "Okay."),
    ("descriptive", "turn on the kitchen lights and the hallway light",
     "Turning on the kitchen lights. Turning on the hallway light."),
])
async def test_acknowledgement_styles(h, style, text, said):
    h.entry.options["acknowledgement"] = style
    out = await pipeline_say(h, text, ARCH_B)
    assert out["speech"] == said


@pytest.mark.parametrize("text", ["turn off the lamp", "what's the bedroom temperature", "what lights are on",
                                  "turn off the network rack", "set a timer for five minutes"])
async def test_never_shortened(h, text):
    """Errors, answers and timers keep their words even in the short style."""
    out = await pipeline_say(h, text, ARCH_B, device_id=DEV)
    assert out["speech"] != "Okay.", text


async def test_unlocking_is_always_described(h):
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    async_expose_entity(h.hass, "conversation", "lock.front_door", True)
    out = await pipeline_say(h, "unlock the front door", ARCH_B)
    assert out["speech"] == "Unlocking the front door."
