"""Heard on a Voice PE in a living room with "livingroom lamp" and "livingroom lamp 2", grouped by the owner as
"Living room lamps": "turn on the lamp" asked "Which lamp, the living room livingroom lamp 2 or …?". The owner's
group of exactly those lamps is what they mean; without one it still asks, in plain names."""
import pytest

pytest.importorskip("homeassistant")

from house_ha import ARCH_A, ARCH_B, build, pipeline_say, stop  # noqa: E402

SAT = "assist_satellite.living_room_speaker"


@pytest.fixture
async def h(tmp_path):
    from homeassistant.components import conversation
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    from homeassistant.helpers import area_registry as ar, entity_registry as er
    house = await build(tmp_path)
    ents, living = er.async_get(house.hass), ar.async_get(house.hass).async_get_area_by_name("Living Room").id
    for eid, name in (("light.living_room_lamp", "livingroom lamp"), ("light.living_room_lamp_2", "livingroom lamp 2"),
                      ("assist_satellite.living_room_speaker", "Living room speaker")):
        domain, obj = eid.split(".")
        ents.async_get_or_create(domain, "demo", obj, suggested_object_id=obj)
        ents.async_update_entity(eid, area_id=living, original_name=name)
        house.hass.states.async_set(eid, "off" if domain == "light" else "idle", {"friendly_name": name})
        async_expose_entity(house.hass, conversation.DOMAIN, eid, domain == "light")
    house.hass.states.async_set("light.bedroom_lamp", "off", {"friendly_name": "Bedside light"})
    house.lamps = ["light.living_room_lamp", "light.living_room_lamp_2"]
    yield house
    await stop(house)


def _group(h, exposed=True):
    from homeassistant.components import conversation
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    h.hass.states.async_set("light.living_room_lamps", "off", {"friendly_name": "Living room lamps",
                                                               "entity_id": h.lamps})
    async_expose_entity(h.hass, conversation.DOMAIN, "light.living_room_lamps", exposed)


@pytest.mark.parametrize("text", ["turn on the lamp", "turn the living room lamp on"])
async def test_the_owners_group_is_used(h, text):
    _group(h)
    out = await pipeline_say(h, text, ARCH_B, satellite_id=SAT)
    switched = {e for c in h.calls for e in (c[2] if isinstance(c[2], list) else [c[2]])}
    assert switched == {"light.living_room_lamps"}, (out, h.calls)
    assert not out["speech"].endswith("?")


async def test_without_a_group_it_asks_in_plain_names(h):
    out = await pipeline_say(h, "turn on the lamp", ARCH_B, satellite_id=SAT)
    assert h.calls == [] and out["speech"].startswith("Which lamp"), out["speech"]
    assert "living room livingroom" not in out["speech"], out["speech"]


async def test_a_hidden_group_isnt_used(h):
    _group(h, exposed=False)
    out = await pipeline_say(h, "turn on the lamp", ARCH_B, satellite_id=SAT)
    assert h.calls == [] and out["speech"].startswith("Which lamp"), out["speech"]


async def _run_native_later(h):
    from homeassistant.components.intent.const import TIMER_DATA
    manager = h.hass.data[TIMER_DATA]
    for timer_id in list(manager.timers):
        timer = manager.timers.pop(timer_id)
        if timer.conversation_command:
            await manager._async_run_conversation_command(timer)
    await h.hass.async_block_till_done()


async def test_a_command_for_later_asks_now_not_when_nobody_is_there(h):
    from homeassistant.components.intent.const import TIMER_DATA
    out = await pipeline_say(h, "turn the living room lamp off in one minute", ARCH_B, satellite_id=SAT)
    assert out["speech"].startswith("Which"), out["speech"]
    assert not h.hass.data[TIMER_DATA].timers


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
async def test_a_command_for_later_uses_the_group(h, arch):
    _group(h)
    await pipeline_say(h, "turn the living room lamp off in one minute", arch, satellite_id=SAT)
    assert h.calls == []
    await _run_native_later(h)
    switched = {e for c in h.calls for e in (c[2] if isinstance(c[2], list) else [c[2]])}
    assert switched == {"light.living_room_lamps"}, h.calls
