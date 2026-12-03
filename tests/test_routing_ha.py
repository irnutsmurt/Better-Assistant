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
    assert out["speech"] == "Turned off the lights"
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
    assert one["speech"] == "Turned on the light" and two["speech"] == "Bedroom temperature is 19.5 °C"
    assert not one["continue"] and not two["continue"]


async def test_a_fault_of_ours_doesnt_take_native_commands_down(h):
    async def broken(text, user_input):
        raise RuntimeError("bug")
    h.skills.ringing_reply = broken
    out = await pipeline_say(h, "turn on the hallway light", ARCH_B)
    assert out["speech"] == "Turned on the light" and h.calls
