"""A small house inside a bare Home Assistant running the real conversation, intent and Assist pipeline
integrations, with Better Assistant's agent added. Shared by the routing and compound tests."""
import tempfile
import types
from unittest.mock import AsyncMock, MagicMock

from homeassistant import bootstrap, config_entries, loader
from homeassistant.components import conversation
from homeassistant.components.conversation.const import DATA_COMPONENT
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar, entity_registry as er, floor_registry as fr
from homeassistant.setup import async_setup_component

from custom_components.better_assistant import BetterAssistantRuntimeData
from custom_components.better_assistant.conversation import BetterAssistantAgent
from custom_components.better_assistant.skills import Skills
from custom_components.better_assistant.store import BetterAssistantStore

AGENT = "conversation.better_assistant"
# entity_id, name, area, state, attributes, exposed to Assist
ENTITIES = [
    ("light.kitchen_ceiling", "Kitchen ceiling", "kitchen", "on", {}, True),
    ("light.kitchen_under_cabinet", "Under cabinet", "kitchen", "on", {}, True),
    ("switch.kitchen_coffee_plug", "Coffee plug", "kitchen", "on", {"device_class": "outlet"}, True),
    ("light.hallway", "Hallway light", "hallway", "off", {}, True),
    ("light.living_room_lamp", "Lamp", "living_room", "on", {}, True),
    ("light.bedroom_lamp", "Lamp", "bedroom", "off", {}, True),
    ("fan.living_room", "Ceiling fan", "living_room", "on", {}, True),
    ("media_player.living_room_tv", "TV", "living_room", "on", {}, True),
    ("switch.network_rack", "Network rack", "living_room", "on", {"device_class": "outlet"}, False),
    ("cover.garage_door", "Garage door", "garage", "closed", {"device_class": "garage"}, False),
    ("lock.front_door", "Front door", "hallway", "locked", {}, False),
    ("sensor.bedroom_temperature", "Bedroom temperature", "bedroom", "19.5",
     {"device_class": "temperature", "unit_of_measurement": "°C"}, True),
]
AREAS = {"kitchen": ("Kitchen", "downstairs"), "hallway": ("Hallway", "downstairs"),
         "living_room": ("Living Room", "downstairs"), "bedroom": ("Bedroom", "upstairs"),
         "garage": ("Garage", "downstairs")}
SERVICES = ("turn_on", "turn_off", "toggle", "open_cover", "close_cover", "lock", "unlock", "media_pause",
            "media_play", "media_stop", "volume_set")


async def build(tmp_path, options=None):
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    hass.http = MagicMock()                                   # the integrations only register views on it
    hass.http.async_register_static_paths = AsyncMock()
    hass.config.components.add("http")
    for domain in ("homeassistant", "conversation", "intent", "assist_pipeline"):
        assert await async_setup_component(hass, domain, {}), domain
    floors, areas, ents = fr.async_get(hass), ar.async_get(hass), er.async_get(hass)
    floor_ids = {f: floors.async_create(f.title()).floor_id for f in ("downstairs", "upstairs")}
    area_ids = {key: areas.async_create(name, floor_id=floor_ids[floor]).id for key, (name, floor) in AREAS.items()}
    calls: list[tuple[str, str, object]] = []

    async def record(call):
        calls.append((call.domain, call.service, call.data.get("entity_id")))

    for eid, name, area, state, attrs, exposed in ENTITIES:
        domain, obj = eid.split(".")
        ents.async_get_or_create(domain, "demo", obj, suggested_object_id=obj)
        ents.async_update_entity(eid, area_id=area_ids[area], original_name=name)
        hass.states.async_set(eid, state, {"friendly_name": name, **attrs})
        async_expose_entity(hass, conversation.DOMAIN, eid, exposed)
        for svc in SERVICES:
            if not hass.services.has_service(domain, svc):
                hass.services.async_register(domain, svc, record)
    entry = types.SimpleNamespace(entry_id="x", options=dict(options or {}), data={})
    store = BetterAssistantStore(hass, "x")
    await store.async_load()
    store.data["detected"] = {"protected": ["lock.front_door", "cover.garage_door"],
                              "satellites": [{"entity_id": "assist_satellite.kitchen"}]}
    entry.runtime_data = BetterAssistantRuntimeData(store=store)
    skills = Skills(hass, entry)
    await skills.async_start()
    entry.runtime_data.skills = skills
    agent = BetterAssistantAgent(entry)
    agent.entity_id = AGENT
    await hass.data[DATA_COMPONENT].async_add_entities([agent])
    await hass.async_block_till_done()
    return types.SimpleNamespace(hass=hass, calls=calls, entry=entry, skills=skills, agent=agent,
                                 area_ids=area_ids)


async def converse(h, text, agent_id=AGENT, device_id=None, satellite_id=None, conversation_id=None):
    """One sentence straight to an agent. (speech, response)."""
    result = await conversation.async_converse(h.hass, text, conversation_id, Context(), "en", agent_id=agent_id,
                                               device_id=device_id, satellite_id=satellite_id)
    return result.response.speech.get("plain", {}).get("speech", ""), result


async def stop(h):
    h.skills.async_stop()
    await h.hass.async_stop(force=True)


ARCH_A = "native_first"       # today: pipeline "prefer handling commands locally" on, this agent gets leftovers
ARCH_B = "assistant_first"    # every sentence to this agent, which hands Home Assistant's commands back to it


def set_arch(h, arch):
    if isinstance(h.entry.options, dict):
        h.entry.options["assistant_first"] = arch == ARCH_B
    elif h.entry.options.get("assistant_first") != (arch == ARCH_B):     # a real config entry
        h.hass.config_entries.async_update_entry(h.entry, options={**h.entry.options, "assistant_first": arch == ARCH_B})


async def pipeline_say(h, text, arch, satellite_id=None, device_id=None, conversation_id=None):
    """Text through a real Assist pipeline (intent stage only). The intent-end event's data, plus 'ms'."""
    import time

    from homeassistant.components.assist_pipeline import PipelineStage
    from homeassistant.components.assist_pipeline.models import Pipeline, PipelineEventType
    from homeassistant.components.assist_pipeline.run import PipelineInput, PipelineRun
    from homeassistant.helpers import chat_session

    set_arch(h, arch)
    pipeline = Pipeline(conversation_engine=AGENT, conversation_language="en", language="en", name=arch,
                        stt_engine=None, stt_language=None, tts_engine=None, tts_language=None, tts_voice=None,
                        wake_word_entity=None, wake_word_id=None, prefer_local_intents=arch == ARCH_A)
    events = []
    run = PipelineRun(h.hass, context=Context(), pipeline=pipeline, start_stage=PipelineStage.INTENT,
                      end_stage=PipelineStage.INTENT, event_callback=events.append)
    start = time.perf_counter()
    with chat_session.async_get_chat_session(h.hass, conversation_id, context=Context()) as session:
        await PipelineInput(run=run, session=session, intent_input=text, satellite_id=satellite_id,
                            device_id=device_id).execute(validate=True)
    ms = (time.perf_counter() - start) * 1000
    end = next((e.data for e in events if e.type == PipelineEventType.INTENT_END), None)
    error = next((e.data for e in events if e.type == PipelineEventType.ERROR), None)
    out = dict(end or {"error": error})
    response = (out.get("intent_output") or {}).get("response") or {}
    out["speech"] = response.get("speech", {}).get("plain", {}).get("speech", "")
    out["error_code"] = (response.get("data") or {}).get("code")
    out["conversation_id"] = (out.get("intent_output") or {}).get("conversation_id")
    out["continue"] = (out.get("intent_output") or {}).get("continue_conversation")
    out["ms"] = ms
    return out
