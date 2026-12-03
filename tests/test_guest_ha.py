"""Secure-by-default guest mode: ending it is protected unless an administrator turns protection off. With a
passphrase it ends by voice with the passphrase; without one only an administrator can end it (the app, a
dashboard). Neither this agent, Home Assistant's own agent, near-miss wording nor a list can get round it."""
import asyncio

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.homeassistant.exposed_entities import async_should_expose  # noqa: E402
from homeassistant.core import Context  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402

from custom_components.better_assistant.security import GUEST_ADMIN_ONLY  # noqa: E402
from house_ha import build, converse, stop  # noqa: E402

SWITCH = "switch.better_assistant_guest_mode"
AGENTS = pytest.mark.parametrize("agent", ["conversation.better_assistant", "conversation.home_assistant"])
TRIES = ["turn off guest mode", "guest mode off", "switch off guest mode", "turn of the guest mod",
         "turn on the hallway light and turn off guest mode", "please turn off guest mode now",
         "disable guest mode", "turn off the guest mode switch"]


async def _house(tmp_path, security=None):
    h = await build(tmp_path, {"security": security} if security is not None else None)
    er.async_get(h.hass).async_get_or_create("switch", "better_assistant", "x_guest_mode",
                                             suggested_object_id="better_assistant_guest_mode",
                                             original_name="Guest mode")
    h.hass.states.async_set(SWITCH, "on", {"friendly_name": "Guest mode"})
    h.skills.apply_door_hiding()
    await h.skills.set_guest(True)
    return h


@pytest.fixture
async def h(tmp_path):
    house = await _house(tmp_path)                      # a fresh install: no security options at all
    yield house
    await stop(house)


async def test_protected_by_default_and_hidden_from_assist(h):
    assert h.skills.guest_protected() and not h.skills.guest_needs_passphrase()
    assert not async_should_expose(h.hass, "conversation", SWITCH)


@AGENTS
@pytest.mark.parametrize("text", TRIES)
async def test_no_passphrase_voice_cant_end_it(h, agent, text):
    await converse(h, text, agent_id=agent, satellite_id="assist_satellite.kitchen")
    assert h.skills.guest_on(), text
    assert not [c for c in h.calls if c[2] == SWITCH or c[2] == [SWITCH]]


async def test_the_reply_says_how(h):
    speech, _ = await converse(h, "turn off guest mode", satellite_id="assist_satellite.kitchen")
    assert speech == GUEST_ADMIN_ONLY


async def test_two_speakers_at_once_cant_slip_past(h):
    await asyncio.gather(*(converse(h, t, satellite_id=f"assist_satellite.s{i}") for i, t in enumerate(TRIES)))
    assert h.skills.guest_on()


async def test_with_a_passphrase_it_needs_the_passphrase(tmp_path):
    h = await _house(tmp_path, {"passphrase": "blue kettle sings"})
    try:
        await converse(h, "turn off guest mode, passphrase red kettle")
        assert h.skills.guest_on()
        await converse(h, "turn off guest mode, passphrase blue kettle sings")
        assert not h.skills.guest_on()
    finally:
        await stop(h)


async def test_an_explicit_choice_to_unprotect_is_kept(tmp_path):
    """An administrator turned protection off before this version: upgrades keep that."""
    h = await _house(tmp_path, {"require_guest": False})
    try:
        assert async_should_expose(h.hass, "conversation", SWITCH)
        await converse(h, "turn off guest mode")
        assert not h.skills.guest_on()
    finally:
        await stop(h)


async def test_switch_only_for_administrators_while_protected(h):
    from homeassistant.auth import auth_manager_from_config

    from custom_components.better_assistant.switch import ModeSwitch
    h.hass.auth = await auth_manager_from_config(h.hass, [{"type": "homeassistant"}], [])
    admin = await h.hass.auth.async_create_user("Admin", group_ids=["system-admin"])
    guest = await h.hass.auth.async_create_user("Visitor", group_ids=["system-users"])
    sw = ModeSwitch(h.entry, "guest", "guest_mode", "mdi:account-group")
    sw.hass, sw.entity_id = h.hass, SWITCH
    sw.async_write_ha_state = lambda: None
    sw.async_set_context(Context(user_id=guest.id))
    with pytest.raises(HomeAssistantError):
        await sw.async_turn_off()
    assert h.skills.guest_on()
    sw.async_set_context(Context(user_id=None))                   # an automation an administrator built
    await sw.async_turn_off()
    assert not h.skills.guest_on()
    await h.skills.set_guest(True)
    sw.async_set_context(Context(user_id=admin.id))
    await sw.async_turn_off()
    assert not h.skills.guest_on()
