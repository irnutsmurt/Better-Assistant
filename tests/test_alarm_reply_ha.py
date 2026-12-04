"""Heard on a Voice PE: "set an alarm for 2 minutes ahead" rang at 2 PM, and the reply named the speaker you
were talking to ("on the jones homeassistant assist satellite")."""
import pytest

pytest.importorskip("homeassistant")

from house_ha import ARCH_A, ARCH_B, pipeline_say  # noqa: E402
from households import build_household, rivera, stop  # noqa: E402

HERE = "assist_satellite.living_room_voice_assist_satellite"


@pytest.fixture
async def home(tmp_path):
    h = await build_household(tmp_path, rivera())
    yield h
    await stop(h)


@pytest.mark.parametrize("arch", [ARCH_A, ARCH_B])
@pytest.mark.parametrize("text", ["set an alarm for 2 minutes ahead", "set an alarm for 2 minutes from now",
                                  "set an alarm for 2 minutes"])
async def test_minutes_from_now_and_this_speaker_goes_without_saying(home, arch, text):
    import datetime as dt

    from homeassistant.util import dt as dt_util
    out = await pipeline_say(home, text, arch, satellite_id=HERE)
    said = out["speech"]
    expect = (dt_util.now() + dt.timedelta(minutes=2))
    assert said.startswith("Your alarm is set for"), said
    assert " on the " not in said, said
    alarm = next(iter(home.skills._alarms().values()))
    at = dt_util.parse_datetime(alarm["next"])
    assert abs((at - expect).total_seconds()) < 90, (said, at)


async def test_another_speaker_is_named_by_its_room(home):
    out = await pipeline_say(home, "set an alarm for 7 in the kitchen", ARCH_B, satellite_id=HERE)
    assert "kitchen speaker" in out["speech"].lower() and "assist satellite" not in out["speech"].lower(), out["speech"]
