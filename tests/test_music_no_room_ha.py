"""Heard on a Voice PE: "pause", "stop" and "turn it up" got "Sorry, no media player in the Living Room area is
exposed". Music Assistant's player was on the speaker but in no room and not exposed, so Home Assistant's own
media commands couldn't find it. Better Assistant first, the music this speaker plays is controlled anyway."""
import pytest

pytest.importorskip("homeassistant")

from house_ha import ARCH_B, pipeline_say  # noqa: E402
from households import build_household, rivera, stop  # noqa: E402

SAT = "assist_satellite.living_room_voice_assist_satellite"
PLAYER = "media_player.living_room_speaker"


@pytest.fixture
async def home(tmp_path):
    from homeassistant.components import conversation
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    h = await build_household(tmp_path, rivera())
    ents, devs = er.async_get(h.hass), dr.async_get(h.hass)
    reg = ents.async_get(PLAYER)
    ents.async_update_entity(PLAYER, area_id=None)
    devs.async_update_device(reg.device_id, area_id=None)
    async_expose_entity(h.hass, conversation.DOMAIN, PLAYER, False)
    for sat in h.skills.store.detected.get("satellites") or []:
        if sat.get("entity_id") == SAT:
            sat["here_player"] = PLAYER
    yield h
    await stop(h)


@pytest.mark.parametrize("text, service", [("pause", "media_pause"), ("pause the music", "media_pause"),
                                           ("turn it up", "volume_set"),
                                           ("next song", "media_next_track")])
async def test_music_on_this_speaker_is_controlled(home, text, service):
    out = await pipeline_say(home, text, ARCH_B, satellite_id=SAT)
    done = [(str(c[1]), c[2]) for c in home.calls]
    assert any(s == service and PLAYER in (e if isinstance(e, list) else [e]) for s, e in done), (out["speech"], done)
    assert "no media player" not in out["speech"].lower()
