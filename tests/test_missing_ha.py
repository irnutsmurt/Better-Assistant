"""Asking for something a home can't do by voice gets the right reason: not installed, installed but hidden from
Assist, or installed but unavailable. Fictional households (tests/households.py), assistant first."""
import pytest

pytest.importorskip("homeassistant")

from house_ha import ARCH_B, pipeline_say  # noqa: E402
from households import build_household, rivera, stop, studio  # noqa: E402

KITCHEN = "assist_satellite.kitchen_voice_assist_satellite"


@pytest.fixture
async def h(tmp_path):
    house = await build_household(tmp_path, rivera())
    yield house
    await stop(house)


async def test_not_exposed_device_says_so(h):
    # by room: Home Assistant's own answer names the reason ("no light in the Guest Room area is exposed")
    out = await pipeline_say(h, "turn off the guest room light", ARCH_B, satellite_id=KITCHEN)
    assert "expose" in out["speech"].lower() and h.calls == []
    # by its own name: ours
    out = await pipeline_say(h, "turn off guest room light", ARCH_B, satellite_id="assist_satellite.bedroom_voice_assist_satellite")
    assert "expose" in out["speech"].lower() and h.calls == []


async def test_unavailable_device_says_so(h):
    out = await pipeline_say(h, "turn on the bathroom light", ARCH_B, satellite_id=KITCHEN)
    assert "unavailable right now" in out["speech"] and h.calls == []


async def test_room_with_only_hidden_lights(h):
    out = await pipeline_say(h, "turn off the guest room", ARCH_B, satellite_id=KITCHEN)
    assert "aren't available to voice commands" in out["speech"] and h.calls == []


async def test_room_with_only_unavailable_lights(h):
    out = await pipeline_say(h, "turn on the upstairs bathroom", ARCH_B, satellite_id=KITCHEN)
    assert "unavailable right now" in out["speech"]


async def test_alarm_panel_hidden_from_assist(h):
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    for eid in ("lock.front_door", "lock.back_door", "cover.garage_door"):
        async_expose_entity(h.hass, "conversation", eid, False)
    out = await pipeline_say(h, "is the front door locked", ARCH_B, satellite_id=KITCHEN)
    assert "locked" in out["speech"]                      # our own door answer works without Assist exposure


async def test_not_installed(tmp_path):
    house = await build_household(tmp_path, studio())
    try:
        out = await pipeline_say(house, "turn off the tv", ARCH_B,
                                 satellite_id="assist_satellite.studio_voice_assist_satellite")
        assert out["speech"] == "There's no TV set up in Home Assistant yet."
    finally:
        await stop(house)
