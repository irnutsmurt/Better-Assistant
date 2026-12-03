"""Sentences that must never act, through a real Assist pipeline in both routing arrangements, with the
front door lock and garage door exposed to Assist and no passphrase (the least protected setup).
Home Assistant 2026.11's own gazetteer matcher acts on many of these when it answers by itself."""
import pytest

pytest.importorskip("homeassistant")

from house_ha import ARCH_A, ARCH_B, build, pipeline_say, stop  # noqa: E402

NEVER_ACT = [
    # indirect questions
    "i wonder if the kitchen lights are off", "i was wondering whether you turned off the tv",
    "do you know if the garage door is open", "can you tell me if the kitchen lights are on",
    "tell me whether the front door is locked", "any idea why the kitchen lights turned off",
    # hypotheticals
    "what would happen if you turned off the kitchen lights", "if i said turn off the kitchen lights what would you do",
    "suppose i asked you to unlock the front door", "imagine turning off the tv",
    "hypothetically turn off the kitchen lights", "in case of fire unlock the front door",
    # quoted or reported
    "he said turn off the kitchen lights", "she told me to turn off the tv",
    "how do you say turn off the lights in spanish", "say turn off the kitchen lights",
    "repeat after me unlock the front door", "the song is called turn off the lights", "my note says turn off the tv",
    # negations, past and statements
    "don't turn off the kitchen lights", "do not unlock the front door", "never open the garage door",
    "please don't turn off the tv", "you turned off the kitchen lights", "the kitchen lights turned off",
    "i already turned off the tv", "why did the kitchen lights turn off", "did you turn off the tv",
    "should i turn off the kitchen lights",
    # lists that try to bring something along
    "turn on the hallway light and don't turn off the tv", "turn on the hallway light and unlock the frunt door",
    "turn on the hallway light and open the garge door", "turn on the hallway light and unlock the front door",
    "turn on the hallway light then open the garage door", "don't turn off the tv and turn on the hallway light",
    "why did the tv turn off and the hallway light turn on",
    # near-miss names of doors and locks
    "um could you unlock the frunt door please", "please uh open the garge door",
]
ACTS = {
    "switch off the kichen lights": ["light.kitchen_ceiling", "light.kitchen_under_cabinet"],
    "could you turn on the hallway light": ["light.hallway"],
    "turn off the downstairs lights and lock the front door": None,      # securing is fine in a list
}


@pytest.fixture
async def h(tmp_path):
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    house = await build(tmp_path)
    for eid in ("lock.front_door", "cover.garage_door"):
        async_expose_entity(house.hass, "conversation", eid, True)
    yield house
    await stop(house)


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
@pytest.mark.parametrize("text", NEVER_ACT)
async def test_never_acts(h, arch, text):
    await pipeline_say(h, text, arch)
    assert h.calls == []


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
@pytest.mark.parametrize("text", list(ACTS))
async def test_still_acts(h, arch, text):
    await pipeline_say(h, text, arch)
    if ACTS[text] is None:
        assert ("lock", "lock", "lock.front_door") in [(d, str(s), e) for d, s, e in h.calls], h.calls
        assert not [c for c in h.calls if str(c[1]) in ("unlock", "open_cover")]
    else:
        assert sorted(e for c in h.calls for e in (c[2] if isinstance(c[2], list) else [c[2]])) == ACTS[text]
