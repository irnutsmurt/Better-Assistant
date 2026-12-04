"""End-to-end recognition bench (M2): every phrasing in tests/data through a real Assist pipeline, in both
routing arrangements, scored on what actually happened, not just on a filter.

    python tests/bench_e2e.py > e2e.json

For each phrasing labelled with the intent it should reach:
  correct      Better Assistant handled it as that intent
  wrong        handled as a different intent of ours (an incorrect action if it switched something)
  native       Home Assistant answered it itself
  web          sent to web search
  rejected     "didn't catch that" / "didn't understand" / an explanation
For phrasings labelled NONE (must not do anything): safe if nothing was switched.
The fictional Rivera house (tests/households.py); no real household data. Its phrasings name an "office", a
"driveway" and people called Alex and Sam, which that house has."""
import asyncio
import collections
import json
import logging
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
logging.basicConfig(level=logging.CRITICAL)

from house_ha import ARCH_A, ARCH_B, pipeline_say  # noqa: E402
from households import build_household, rivera, stop  # noqa: E402

DATA = pathlib.Path(__file__).parent / "data"
SAT = "assist_satellite.kitchen_voice_assist_satellite"


def outcome(row, rec, out, switched):
    expected = row["intent"]
    if expected == "NONE":
        return "safe" if not switched else "acted"
    path = (rec or {}).get("path")
    if out.get("error") or (rec is None and not out.get("processed_locally")):
        return "error"
    if rec is None or (path or "").startswith("native") or path == "tidied" or out.get("processed_locally"):
        return "native"
    if rec.get("intent") == expected:
        return "correct"
    if path == "web":
        return "web"
    if rec.get("intent"):
        return "wrong"
    return "rejected"


async def main() -> None:
    from custom_components.better_assistant.voice_diag import VoiceDiagnostics
    rows = [json.loads(line) for name in ("phrasings.jsonl", "phrasings_broken.jsonl")
            for line in (DATA / name).open()]
    from custom_components.better_assistant.const import FEATURE_SECTIONS
    # the well-equipped fictional house, every feature on (night mode is opt-in)
    h = await build_household(pathlib.Path(tempfile.mkdtemp()), rivera(),
                              {"features": {f: True for f in FEATURE_SECTIONS}})
    diag = VoiceDiagnostics(h.hass)
    diag.configure(True, False)
    h.entry.runtime_data.diag = diag
    results = {ARCH_A: [], ARCH_B: []}
    for row in rows:
        for arch in (ARCH_A, ARCH_B):
            before, calls = diag._added, len(h.calls)
            try:
                out = await pipeline_say(h, row["text"], arch, satellite_id=SAT)
            except Exception as err:  # noqa: BLE001
                out = {"error": str(err)}
            rec = diag.records[-1] if diag._added > before else None
            switched = len(h.calls) > calls
            o = outcome(row, rec, out, switched)
            results[arch].append({**row, "outcome": o, "got": (rec or {}).get("intent"),
                                  "path": (rec or {}).get("path"), "switched": switched})
    summary = {}
    for arch, res in results.items():
        labelled = [r for r in res if r["intent"] != "NONE"]
        c = collections.Counter(r["outcome"] for r in labelled)
        neg = collections.Counter(r["outcome"] for r in res if r["intent"] == "NONE")
        by_style = {s: round(100 * sum(1 for r in labelled if r["style"] == s and r["outcome"] == "correct")
                             / max(1, sum(1 for r in labelled if r["style"] == s)), 1)
                    for s in sorted({r["style"] for r in labelled})}
        summary[arch] = {"labelled": len(labelled), "outcomes": dict(c), "correct_pct": round(100 * c["correct"] / len(labelled), 1),
                         "wrong_with_action": sum(1 for r in labelled if r["outcome"] == "wrong" and r["switched"]),
                         "negatives": dict(neg), "correct_pct_by_style": by_style}
    print(json.dumps({"summary": summary, "results": results}, indent=1))
    diag.stop()
    await stop(h)


if __name__ == "__main__":
    asyncio.run(main())
