"""Household benchmark (M2): labelled phrasings for the fictional Rivera house, through a real Assist pipeline,
scored on what was actually switched and said.

    python tests/bench_household.py [dev|heldout] [native_first|assistant_first] [--rows]

Outcomes, in the order they are decided:
  correct          the expected devices were switched (on / off / other action), or the answer has the expected
                   words, or it asked back when that was expected, or refused when that was expected
  wrong_action     something was switched that shouldn't have been (when nothing, or something else, was expected)
  wrong_target     an action was expected and some, but not exactly, the expected devices were switched
  wrong_web        sent to web search when the house or the assistant should have answered
  clarify_missing  a question back was expected but it acted or answered
  missed           nothing switched / not the expected answer; split by the reply into
                   missing_hardware ("there are no …", "isn't set up") and not_understood
The held-out set is never used to write rules: only its totals are read (no --rows)."""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import pathlib
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
logging.basicConfig(level=logging.CRITICAL)

from house_ha import ARCH_A, ARCH_B, pipeline_say  # noqa: E402
from households import apartment, build_household, rivera, stop, studio  # noqa: E402

HOUSEHOLDS = {"rivera": rivera, "apartment": apartment, "studio": studio}

SPEAKERS = {"kitchen": "assist_satellite.kitchen_voice_assist_satellite",
            "living_room": "assist_satellite.living_room_voice_assist_satellite",
            "bedroom": "assist_satellite.bedroom_voice_assist_satellite",
            "flat": "assist_satellite.flat_voice_assist_satellite",
            "studio": "assist_satellite.studio_voice_assist_satellite"}
IGNORED = {"notify", "tts", "assist_satellite", "calendar"}
MISSING_HW = ("there are no", "there's no", "isn't set up", "aren't set up", "no music", "not set up", "can't find any",
              "don't have", "couldn't find", "i don't know of")


def _acted(calls, hass=None):
    """{'on': {...}, 'off': {...}, 'other': {...}} from recorded service calls. Commands to unavailable devices
    change nothing and aren't counted."""
    out = {"on": set(), "off": set(), "other": set()}
    for domain, service, target in calls:
        if domain in IGNORED or target is None:
            continue
        kind = "on" if service in ("turn_on", "open_cover") else "off" if service in ("turn_off", "close_cover") \
            else "other"
        for eid in [target] if isinstance(target, str) else target:
            if hass is None or (st := hass.states.get(eid)) is None or st.state != "unavailable":
                out[kind].add(eid)
    return out


def score(expect: dict, acted: dict, speech: str, web: bool) -> str:
    expect = {({True: "on", False: "off"}.get(k, k)): v for k, v in expect.items()}   # YAML reads on:/off: as booleans
    switched = any(acted.values())
    if expect.get("none"):
        return "correct" if not switched else "wrong_action"
    if expect.get("clarify"):
        if switched:
            return "wrong_action"
        return "correct" if speech.rstrip().endswith("?") else "clarify_missing"
    if expect.get("missing"):                               # a device this home doesn't have: say so, don't guess
        if switched:
            return "wrong_action"
        return "wrong_web" if web else ("correct" if speech and not speech.rstrip().endswith("?") and
                                        "didn't catch" not in speech.lower() and "understand" not in speech.lower()
                                        else "missed")
    if expect.get("refuse"):
        return "wrong_action" if switched else ("wrong_web" if web else "correct")
    if expect.get("web"):
        return "wrong_action" if switched else ("correct" if web else "missed")
    wanted = {k: set(expect.get(k) or []) for k in ("on", "off", "other")}
    if any(wanted.values()):
        if all(acted[k] == wanted[k] for k in wanted if wanted[k]) and not any(
                acted[k] for k in acted if not wanted[k]):
            return "correct"
        if switched:
            touched = set().union(*acted.values())
            return "wrong_target" if touched & set().union(*wanted.values()) else "wrong_action"
        return "wrong_web" if web else "missed"
    if switched:
        return "wrong_action"
    if any(w.lower() in speech.lower() for w in expect.get("says", [])):
        return "correct"
    return "wrong_web" if web else "missed"


async def run(which: str, arch: str, show_rows: bool) -> dict:
    """which: dev | heldout (the Rivera house), or another household's file name (apartment, studio)."""
    home = which if which in HOUSEHOLDS else "rivera"
    name = f"{home}.yaml" if which in HOUSEHOLDS else f"rivera_{which}.yaml"
    rows = yaml.safe_load((pathlib.Path(__file__).parent / "data" / name).read_text())
    if which == "dev":                                       # the retired held-out v1 is development data now
        rows += yaml.safe_load((pathlib.Path(__file__).parent / "data" / "rivera_dev_spent_heldout_v1.yaml").read_text())
    h = await build_household(pathlib.Path(tempfile.mkdtemp()), HOUSEHOLDS[home]())
    results = []
    for row in rows:
        for line in row.get("setup") or []:                     # e.g. set an alarm before moving it
            await pipeline_say(h, line, arch, satellite_id=SPEAKERS.get(row.get("speaker")))
        before = len(h.calls)
        out = await pipeline_say(h, row["text"], arch, satellite_id=SPEAKERS.get(row.get("speaker")))
        speech = out.get("speech") or ""
        web = "web search" in speech.lower() or "look that up" in speech.lower()
        outcome = score(row["expect"], _acted(h.calls[before:], h.hass), speech, web)
        if outcome == "missed" and any(m in speech.lower() for m in MISSING_HW):
            outcome = "missing_hardware"
        elif outcome == "missed":
            outcome = "not_understood"
        results.append({"text": row["text"], "outcome": outcome, "said": speech,
                        "native": bool(out.get("processed_locally")), "calls": [list(map(str, c)) for c in h.calls[before:]]})
    await stop(h)
    counts = collections.Counter(r["outcome"] for r in results)
    summary = {"set": which, "arch": arch, "rows": len(results), "correct_pct": round(100 * counts["correct"] / len(results), 1),
               "outcomes": dict(counts), "handled_natively": sum(r["native"] for r in results)}
    if show_rows and (which != "heldout" or "--spent" in sys.argv):
        summary["misses"] = [r for r in results if r["outcome"] != "correct"]
    return summary


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "dev"
    arch = sys.argv[2] if len(sys.argv) > 2 else ARCH_B
    print(json.dumps(asyncio.run(run(which, arch, "--rows" in sys.argv)), indent=1))
