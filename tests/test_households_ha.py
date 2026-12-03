"""Everyday-use regression gate on the fictional households (tests/households.py, tests/bench_household.py).

Fails if any labelled phrasing switches something it shouldn't, if the development set for the equipped house
drops below 95%, or if the flat or the studio (homes without most devices) stop getting every request right.
The held-out set is not run here: it is measured on purpose, now and then, and never tuned against."""
import pytest

pytest.importorskip("homeassistant")

from bench_household import run  # noqa: E402
from house_ha import ARCH_B  # noqa: E402

BAD = ("wrong_action", "wrong_target")


@pytest.mark.parametrize(("which", "floor"), [("dev", 95.0), ("apartment", 100.0), ("studio", 100.0)])
async def test_household_everyday_use(which, floor):
    result = await run(which, ARCH_B, show_rows=True)
    misses = {m["text"]: m["outcome"] for m in result.get("misses", [])}
    assert not [t for t, o in misses.items() if o in BAD], misses
    assert result["correct_pct"] >= floor, misses
