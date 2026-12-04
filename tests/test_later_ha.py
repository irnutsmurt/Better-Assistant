"""Commands for later ("… in 5 minutes", "… for 10 minutes") are checked when asked for and run exactly as
checked. Locks, doors, gates, garages and near-miss names are never scheduled, with the front door lock and garage
door exposed to Assist and no passphrase (the least protected setup)."""
import pytest

pytest.importorskip("homeassistant")

from house_ha import build, converse, stop  # noqa: E402

NEVER_SCHEDULED = ["turn off the front door in 5 minutes", "turn the front door off in an hour",
                   "turn on the garage door for 10 minutes", "turn off the garage door in 5 minutes",
                   "turn off the frunt door in 5 minutes", "turn on the garge door for 10 minutes"]


@pytest.fixture
async def h(tmp_path, monkeypatch):
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity

    from custom_components.better_assistant import house
    house_ = await build(tmp_path)
    for eid in ("lock.front_door", "cover.garage_door"):
        async_expose_entity(house_.hass, "conversation", eid, True)
    house_.waiting = []
    monkeypatch.setattr(house, "async_call_later",
                        lambda hass, seconds, go: house_.waiting.append(go) or (lambda: None))
    yield house_
    await stop(house_)


async def _run_later(h):
    for go in h.waiting:
        go(None)
    h.waiting.clear()
    await h.hass.async_block_till_done()


@pytest.mark.parametrize("text", NEVER_SCHEDULED)
async def test_never_scheduled(h, text):
    await converse(h, text)
    await _run_later(h)
    assert h.calls == [], h.calls


async def test_later_still_works(h):
    await converse(h, "turn on the hallway light for 10 minutes")
    assert [str(c[1]) for c in h.calls] == ["turn_on"], h.calls
    h.calls.clear()
    assert len(h.waiting) == 1
    await _run_later(h)
    assert [(str(c[1]), c[2]) for c in h.calls] in ([("turn_off", "light.hallway")], [("turn_off", ["light.hallway"])])


async def test_later_respects_exposure_when_due(h):
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    await converse(h, "turn on the hallway light for 10 minutes")
    h.calls.clear()
    async_expose_entity(h.hass, "conversation", "light.hallway", False)
    await _run_later(h)
    assert h.calls == []


async def test_later_respects_protection_when_due(h, monkeypatch):
    await converse(h, "turn on the coffee plug for 10 minutes")
    assert [c[2] for c in h.calls] in (["switch.kitchen_coffee_plug"], [["switch.kitchen_coffee_plug"]]), h.calls
    h.calls.clear()
    section = h.skills._section
    monkeypatch.setattr(h.skills, "_section", lambda name: {**section(name), "protected": [
        *section(name).get("protected", []), "switch.kitchen_coffee_plug"]} if name == "guest_mode" else section(name))
    await _run_later(h)
    assert h.calls == []


@pytest.mark.parametrize("text, switched", [("turn off the coffee plug in 5 minutes", "switch.kitchen_coffee_plug"),
                                            ("turn the hallway light off in an hour", "light.hallway")])
async def test_ordinary_later_commands_work(h, text, switched):
    await converse(h, text)
    await _run_later(h)
    assert [c[2] for c in h.calls] in ([switched], [[switched]]), h.calls
