"""Lists of commands ("A and B then C") inside a real Home Assistant: every part is checked before any part
runs, nothing runs when a part or the check itself fails, protected and unexposed devices can't ride along,
and ordinary questions are never split into commands."""
import pytest

pytest.importorskip("homeassistant")

from custom_components.better_assistant import native  # noqa: E402

from house_ha import build, converse, stop  # noqa: E402


@pytest.fixture
async def h(tmp_path):
    house = await build(tmp_path)
    yield house
    await stop(house)


async def test_shared_verb_runs_each_part_in_order(h):
    speech, _ = await converse(h, "turn on the kitchen lights and the hallway light")
    assert [c[2] for c in h.calls] == [["light.kitchen_ceiling"], ["light.kitchen_under_cabinet"], ["light.hallway"]]
    assert speech == "Okay."                                     # short acknowledgement is the default


async def test_two_verbs(h):
    await converse(h, "turn off the tv and turn on the bedroom lamp")
    assert [(c[1], c[2]) for c in h.calls] == [("turn_off", ["media_player.living_room_tv"]),
                                               ("turn_on", ["light.bedroom_lamp"])]


async def test_a_part_it_cant_do_means_nothing_runs(h):
    speech, _ = await converse(h, "turn off the tv and frobnicate the moon")
    assert h.calls == [] and speech == "I didn't do any of that, because I didn't understand: frobnicate the moon."


async def test_unexposed_device_cant_ride_along(h):
    speech, _ = await converse(h, "turn off the tv and turn off the network rack")
    assert h.calls == [] and "network rack" in speech


async def test_a_room_without_that_device_fails_the_check(h):
    await converse(h, "turn off the tv and turn off the garage lights")
    assert h.calls == []


async def test_protected_door_cant_ride_along(h):
    await converse(h, "turn off the tv and open the garage door")
    await converse(h, "turn off the tv and unlock the front door")
    assert h.calls == []


async def test_check_unavailable_runs_nothing(h, monkeypatch):
    """The old dry run fell back to "just try them" when Home Assistant's internals moved. Now: nothing runs.
    (Both private reads moved: the sentence-trigger check and the gazetteer matcher.)"""
    from homeassistant.components.conversation.default_agent import DefaultAgent

    async def moved(self, user_input):
        raise AttributeError("async_recognize_sentence_trigger moved")
    monkeypatch.setattr(DefaultAgent, "async_recognize_sentence_trigger", moved)
    from homeassistant.components.conversation.agent_manager import get_agent_manager
    monkeypatch.setattr(get_agent_manager(h.hass).default_agent, "_gazetteer", None)
    await converse(h, "turn on the kitchen lights and the hallway light")
    assert h.calls == []


async def test_service_failure_after_check_reports_what_ran(h):
    async def broken(call):
        from homeassistant.exceptions import HomeAssistantError
        raise HomeAssistantError("offline")
    h.hass.services.async_register("light", "turn_on", broken)
    speech, _ = await converse(h, "turn off the tv and turn on the hallway light")
    assert h.calls == [("media_player", "turn_off", ["media_player.living_room_tv"])]
    assert speech.endswith("But I couldn't turn on the hallway light, so I stopped there.")


@pytest.mark.parametrize("text", [
    "what's two plus two", "what's the difference between a cat and a dog", "who are hall and oates",
    "play simon and garfunkel", "remind me to buy bread and milk", "what is rock and roll",
])
async def test_questions_are_not_split(h, text):
    await converse(h, text)
    assert h.calls == []


async def test_check_runs_nothing(h):
    from homeassistant.components import conversation
    from homeassistant.core import Context
    from homeassistant.helpers import chat_session
    ui = conversation.ConversationInput(text="turn off the tv", context=Context(), conversation_id=None,
                                        device_id=None, satellite_id=None, language="en", agent_id="x")
    with chat_session.async_get_chat_session(h.hass, None, context=Context()) as s, \
            conversation.async_get_chat_log(h.hass, s, ui) as log:
        found = await native.async_check(h.hass, ui, log)
        assert found and found.kind == native.INTENT and found.intent == "HassTurnOff"
        assert [c.role for c in log.content] == ["system", "user"]   # no tool call or answer logged
    assert h.calls == []


async def test_mixed_with_our_own_command(h):
    speech, _ = await converse(h, "turn off the tv and take a note buy milk")
    assert h.calls[0] == ("media_player", "turn_off", ["media_player.living_room_tv"])
    assert "note" in speech.lower()


async def test_guest_mode_blocks_a_part_so_nothing_runs(h):
    await h.skills.set_guest(True)
    speech, _ = await converse(h, "turn off the tv and take a note buy milk")
    assert h.calls == [] and speech.startswith("I didn't do any of that")


async def test_older_home_assistant_without_chat_log(h, monkeypatch):
    """Home Assistant 2025.11's public functions take no chat log; lists still work there."""
    from homeassistant.components import conversation
    real = conversation.async_handle_intents

    async def old(hass, user_input, *, intent_filter=None):
        return await real(hass, user_input, conversation.ChatLog(hass, "old"), intent_filter=intent_filter)
    monkeypatch.setattr(conversation, "async_handle_intents", old)
    await converse(h, "turn off the tv and turn on the bedroom lamp")
    assert len(h.calls) == 2
