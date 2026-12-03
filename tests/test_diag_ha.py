"""Voice diagnostics inside a bare Home Assistant: the agent records each request (path, intent, calls,
success), words only when asked and never a passphrase, and Assist's pipeline debug runs are read through a
guarded adapter that gives up quietly if Home Assistant changes its internals."""
import types

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components import conversation  # noqa: E402
from homeassistant.components.assist_pipeline.models import PipelineEvent, PipelineEventType  # noqa: E402

from custom_components.better_assistant.conversation import BetterAssistantAgent  # noqa: E402
from custom_components.better_assistant.voice_diag import VoiceDiagnostics, _pipeline_runs  # noqa: E402

from test_security_ha import SECRET, house, ui  # noqa: E402,F401 - the shared house fixture


def agent_for(h, keep_text=False):
    diag = VoiceDiagnostics(h.hass)
    diag.configure(True, keep_text)
    h.entry.runtime_data.diag = diag
    h.entry.runtime_data.skills = h.skills
    agent = BetterAssistantAgent(h.entry)
    agent.hass = h.hass
    agent.entity_id = "conversation.better_assistant"
    return agent, diag


async def ask(agent, text, satellite=None):
    user_input = ui(text, satellite)
    log = conversation.ChatLog(agent.hass, "c1")
    return await agent._async_handle_message(user_input, log)


async def test_a_request_is_recorded_without_words(house):
    house.entry.options = {"security": {"require_doors": False}}       # door protection explicitly off
    house.skills.apply_door_hiding()
    agent, diag = agent_for(house)
    await ask(agent, "open the garage door")
    rec = diag.records[-1]
    assert rec["path"] == "sentence" and rec["intent"] == "DoorOpen"
    assert rec["calls"] == [{"service": "cover.open_cover", "entities": ["cover.garage_door"], "ok": True}]
    assert "heard" not in rec and "said" not in rec and rec["handled_ms"] >= 0
    diag.stop()


async def test_words_kept_only_when_asked_and_never_a_passphrase(house):
    agent, diag = agent_for(house, keep_text=True)
    await ask(agent, "close the garage door")
    assert diag.records[-1]["heard"] == "close the garage door"
    await ask(agent, f"open the garage door, passphrase {SECRET}")
    assert diag.records[-1]["secret"] and "heard" not in diag.records[-1]
    diag.configure(True, False)                                   # turning words off forgets the kept ones
    assert all("heard" not in r for r in diag.records)
    diag.stop()


async def test_a_failed_call_shows_as_failed(house):
    house.entry.options = {"security": {"require_doors": False}}       # door protection explicitly off
    house.skills.apply_door_hiding()
    async def broken(call):
        raise RuntimeError("offline")

    house.hass.services.async_register("cover", "open_cover", broken)
    agent, diag = agent_for(house)
    await ask(agent, "open the garage door")
    assert diag.records[-1]["calls"][0]["ok"] is False
    assert diag.rows()[0]["outcome"] == "action_failed"
    diag.stop()


async def test_off_records_nothing(house):
    agent, diag = agent_for(house)
    diag.configure(False, False)
    await ask(agent, "close the garage door")
    assert not diag.records and diag.rows() == []


def _debug_store(events):
    return types.SimpleNamespace(pipeline_debug={"p1": {"r1": types.SimpleNamespace(events=events)}})


async def test_pipeline_runs_are_read_and_joined(house):
    agent, diag = agent_for(house)
    await ask(agent, "close the garage door", "assist_satellite.hall")
    at = diag.records[-1]["at"]
    E = PipelineEventType
    house.hass.data["assist_pipeline"] = _debug_store([
        PipelineEvent(E.RUN_START, {}, at),
        PipelineEvent(E.STT_END, {"stt_output": {"text": "close the garage door"}}, at),
        PipelineEvent(E.INTENT_START, {"conversation_id": "c1", "device_id": "dev1",
                                       "satellite_id": "assist_satellite.hall", "intent_input": "x"}, at),
        PipelineEvent(E.INTENT_END, {"processed_locally": False, "intent_output": {"response": {}}}, at),
        PipelineEvent(E.RUN_END, None, at),
    ])
    rows = diag.rows()
    assert len(rows) == 1 and rows[0]["intent"] == "DoorClose" and rows[0]["satellite"] == "assist_satellite.hall"
    assert diag.readable is True and "heard" not in rows[0]
    diag.stop()


async def test_a_changed_debug_store_is_ignored(house):
    house.hass.data["assist_pipeline"] = types.SimpleNamespace(pipeline_debug={"p1": ["not", "a", "mapping"]})
    assert _pipeline_runs(house.hass) is None
    house.hass.data["assist_pipeline"] = object()
    assert _pipeline_runs(house.hass) is None
    agent, diag = agent_for(house)
    assert diag.rows() == [] and diag.readable is False
    diag.stop()
