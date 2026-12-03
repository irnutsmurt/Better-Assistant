"""Secure-by-default guest mode: ending it is protected unless an administrator turns protection off. With a
passphrase it ends by voice with the passphrase; without one only an administrator can end it (the app, a
dashboard). Native Assist, near-miss matching, lists and fallback can't get round that, in either routing."""
import asyncio

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.homeassistant.exposed_entities import async_should_expose  # noqa: E402
from homeassistant.core import Context  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402

from custom_components.better_assistant.security import GUEST_ADMIN_ONLY  # noqa: E402
from house_ha import ARCH_A, ARCH_B, build, pipeline_say, stop  # noqa: E402

SWITCH = "switch.better_assistant_guest_mode"
BOTH = pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
TRIES = ["turn off guest mode", "guest mode off", "switch off guest mode", "turn of the guest mod",
         "turn on the hallway light and turn off guest mode", "please turn off guest mode now",
         "disable guest mode"]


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


@BOTH
@pytest.mark.parametrize("text", TRIES)
async def test_no_passphrase_voice_cant_end_it(h, arch, text):
    out = await pipeline_say(h, text, arch, satellite_id="assist_satellite.kitchen")
    assert h.skills.guest_on(), (text, out["speech"])
    assert not [c for c in h.calls if c[2] == SWITCH or c[2] == [SWITCH]]


async def test_the_reply_says_how(h):
    out = await pipeline_say(h, "turn off guest mode", ARCH_B, satellite_id="assist_satellite.kitchen")
    assert out["speech"] == GUEST_ADMIN_ONLY


async def test_two_speakers_at_once_cant_slip_past(h):
    await asyncio.gather(*(pipeline_say(h, t, ARCH_B, satellite_id=f"assist_satellite.s{i}")
                           for i, t in enumerate(TRIES)))
    assert h.skills.guest_on()


async def test_with_a_passphrase_it_needs_the_passphrase(tmp_path):
    h = await _house(tmp_path, {"passphrase": "blue kettle sings"})
    try:
        await pipeline_say(h, "turn off guest mode, passphrase red kettle", ARCH_B)
        assert h.skills.guest_on()
        await pipeline_say(h, "turn off guest mode, passphrase blue kettle sings", ARCH_B)
        assert not h.skills.guest_on()
    finally:
        await stop(h)


async def test_an_explicit_choice_to_unprotect_is_kept(tmp_path):
    """An administrator turned protection off before this version: upgrades keep that."""
    h = await _house(tmp_path, {"require_guest": False})
    try:
        assert async_should_expose(h.hass, "conversation", SWITCH)
        await pipeline_say(h, "turn off guest mode", ARCH_B)
        # the switch is exposed again, so Home Assistant's own command ends it (here, the recorded call)
        assert not h.skills.guest_on() or ("switch", "turn_off", [SWITCH]) in h.calls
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
    sw.async_set_context(Context(user_id=admin.id))
    await sw.async_turn_off()
    assert not h.skills.guest_on()


async def test_diagnostics_export_never_holds_the_passphrase(tmp_path):
    """Words kept on purpose, assistant first: a one-shot passphrase, a wrong one and a spoken answer to
    "What's the passphrase?" never reach the rows that "Save as a file" exports."""
    import json

    from custom_components.better_assistant.voice_diag import VoiceDiagnostics
    h = await _house(tmp_path, {"passphrase": "blue kettle sings"})
    diag = VoiceDiagnostics(h.hass)
    diag.configure(True, True)
    h.entry.runtime_data.diag = diag
    try:
        await pipeline_say(h, "turn off guest mode, passphrase blue kettle wrong", ARCH_B)
        await pipeline_say(h, "turn off guest mode", ARCH_B, satellite_id="assist_satellite.kitchen")
        await pipeline_say(h, "blue kettle sings", ARCH_B, satellite_id="assist_satellite.kitchen")
        exported = json.dumps(diag.rows()).lower()
        assert "kettle" not in exported and not h.skills.guest_on()
    finally:
        diag.stop()
        await stop(h)
