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


# Commands for later are checked when they are asked for, with Home Assistant's strict matching, and run later
# exactly as checked. Letting people in, guest mode and network power are never scheduled, by Better Assistant's
# own "in 5 minutes" or by Home Assistant's: nobody may be there when it happens. ("turn off the front door" is
# Home Assistant's way of unlocking it.) Native first, Home Assistant schedules these before Better Assistant
# hears them; Better Assistant's agent then runs them later, and refuses (test_native_later_runs_safely).
NEVER_SCHEDULED = ["turn off the front door in 5 minutes", "turn the front door off in an hour",
                   "turn on the garage door for 10 minutes", "turn off the garage door in 5 minutes",
                   "turn off the frunt door in 5 minutes", "unlock the front door in 5 minutes",
                   "open the garage door in 10 minutes", "in 5 minutes unlock the front door"]


def _later(h):
    """Commands waiting to run later: Better Assistant's and Home Assistant's."""
    from homeassistant.components.intent.const import TIMER_DATA
    native = [t.conversation_command for t in h.hass.data[TIMER_DATA].timers.values() if t.conversation_command]
    return [k for k in h.skills._timers if k.startswith("later:")] + native


async def _run_native_later(h):
    from homeassistant.components.intent.const import TIMER_DATA
    manager = h.hass.data[TIMER_DATA]
    for timer_id in list(manager.timers):
        timer = manager.timers.pop(timer_id)
        if timer.conversation_command:
            await manager._async_run_conversation_command(timer)
    await h.hass.async_block_till_done()


@pytest.mark.parametrize("text", NEVER_SCHEDULED)
async def test_never_scheduled(h, text):
    out = await pipeline_say(h, text, ARCH_B)
    assert _later(h) == [], out
    assert h.calls == [], h.calls


@pytest.mark.parametrize("text", NEVER_SCHEDULED)
async def test_native_later_runs_safely(h, text):
    await pipeline_say(h, text, ARCH_A)
    await _run_native_later(h)
    assert h.calls == [], h.calls


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
async def test_native_later_still_works(h, arch):
    out = await pipeline_say(h, "turn off the kitchen lights in 5 minutes", arch)
    assert h.calls == [] and _later(h), out
    await _run_native_later(h)
    assert sorted(c[2][0] if isinstance(c[2], list) else c[2] for c in h.calls) == \
        ["light.kitchen_ceiling", "light.kitchen_under_cabinet"], h.calls


async def test_later_runs_what_was_checked(h, monkeypatch):
    from custom_components.better_assistant import house
    waiting = []
    monkeypatch.setattr(house, "async_call_later", lambda hass, seconds, go: waiting.append(go) or (lambda: None))
    out = await pipeline_say(h, "turn on the hallway light for 10 minutes", ARCH_B)
    assert len(waiting) == 1, out
    assert [str(c[1]) for c in h.calls] == ["turn_on"], h.calls
    h.calls.clear()
    waiting[0](None)
    await h.hass.async_block_till_done()
    assert [(str(c[1]), c[2]) for c in h.calls] in ([("turn_off", "light.hallway")], [("turn_off", ["light.hallway"])]), h.calls


@pytest.mark.parametrize("text", ["turn off the network rack in 5 minutes", "in 10 minutes turn off the nas"])
async def test_network_power_never_switched_later(tmp_path, text):
    from households import build_household, rivera
    from households import stop as stop_household
    home = await build_household(tmp_path, rivera())
    try:
        for arch in (ARCH_A, ARCH_B):
            await pipeline_say(home, text, arch, satellite_id="assist_satellite.kitchen_voice_assist_satellite")
            await _run_native_later(home)
            for go in list(home.skills._timers.values()):
                go()                                         # cancel Better Assistant's: none expected
        assert home.calls == [], home.calls
    finally:
        await stop_household(home)


# ... and checked again when they run: what is exposed, excluded from rooms and protected then, not when asked.
@pytest.fixture
def waiting(monkeypatch):
    from custom_components.better_assistant import house
    calls = []
    monkeypatch.setattr(house, "async_call_later", lambda hass, seconds, go: calls.append(go) or (lambda: None))
    return calls


async def _due(h, waiting):
    for go in waiting:
        go(None)
    waiting.clear()
    await h.hass.async_block_till_done()


def _switched(h):
    return sorted(e for c in h.calls for e in (c[2] if isinstance(c[2], list) else [c[2]]))


async def test_later_respects_exposure_when_due(h, waiting):
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    await pipeline_say(h, "turn on the hallway light for 10 minutes", ARCH_B)
    h.calls.clear()
    async_expose_entity(h.hass, "conversation", "light.hallway", False)
    await _due(h, waiting)
    assert h.calls == []


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
async def test_later_room_respects_exclusions_when_due(tmp_path, arch, monkeypatch):
    from households import build_household, rivera
    from households import stop as stop_household
    home = await build_household(tmp_path, rivera())
    try:
        await pipeline_say(home, "turn off the kitchen in 5 minutes", arch,
                           satellite_id="assist_satellite.living_room_voice_assist_satellite")
        assert len(_later(home)) == 1 and home.calls == []
        section = home.skills._section
        monkeypatch.setattr(home.skills, "_section", lambda name: {
            **section(name), "room_exclude": ["light.kitchen_ceiling"]} if name == "rooms_lights" else section(name))
        await _run_native_later(home)
        assert _switched(home) == ["light.kitchen_under_cabinet"], home.calls
    finally:
        await stop_household(home)


async def test_later_respects_protection_when_due(h, waiting, monkeypatch):
    await pipeline_say(h, "turn on the coffee plug for 10 minutes", ARCH_B)
    assert _switched(h) == ["switch.kitchen_coffee_plug"]
    h.calls.clear()
    section = h.skills._section
    monkeypatch.setattr(h.skills, "_section", lambda name: {**section(name), "protected": [
        *section(name).get("protected", []), "switch.kitchen_coffee_plug"]} if name == "guest_mode" else section(name))
    await _due(h, waiting)
    assert h.calls == []


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
@pytest.mark.parametrize("text, switched", [("turn off the coffee plug in 5 minutes", ["switch.kitchen_coffee_plug"]),
                                            ("turn on the hallway light for 10 minutes", ["light.hallway"]),
                                            ("turn the kitchen lights off in an hour",
                                             ["light.kitchen_ceiling", "light.kitchen_under_cabinet"])])
async def test_ordinary_later_commands_work(h, waiting, arch, text, switched):
    out = await pipeline_say(h, text, arch)
    await _due(h, waiting)
    await _run_native_later(h)
    assert sorted(set(_switched(h))) == switched, (out, h.calls)
