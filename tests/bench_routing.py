"""Routing comparison bench (M2): the same sentences through a real Assist pipeline, intent stage only, in
both arrangements. Prints what each did and the time the intent stage took (median and p95 over REPS runs,
Home Assistant's recognition cache cleared before every run so each is a first hearing).

    python tests/bench_routing.py [REPS] > out.json

Not a test (no test_ prefix). Times are this computer's, not a Home Assistant Green or Yellow: compare the
two columns with each other, not with a speaker."""
import asyncio
import json
import logging
import pathlib
import statistics
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
logging.basicConfig(level=logging.CRITICAL)

from house_ha import ARCH_A, ARCH_B, build, pipeline_say, stop  # noqa: E402

SENTENCES = {
    "native wording": ["turn off the kitchen lights", "could you turn the kitchen lights off",
                       "kitchen lights off please", "lights off in the kitchen", "turn the lights off in the kitchen",
                       "please switch the kitchen lights off for me", "turn off the downstairs lights",
                       "turn on the hallway light", "what's the bedroom temperature", "what lights are on"],
    "casual wording": ["go ahead and turn off the kitchen lights", "can you shut off the lights in the kitchen",
                       "um could you turn on the hallway light please", "did i leave any lights on",
                       "switch off the kichen lights"],
    "lists": ["turn on the kitchen lights and the hallway light", "turn off the tv and turn on the bedroom lamp"],
    "refusals": ["turn off the lamp", "turn off the network rack", "open the garage door", "frobnicate the moon"],
    "questions": ["what's two plus two", "who are hall and oates", "what is a kitchen island"],
}


def pct(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, round(p / 100 * (len(values) - 1)))]


async def main(reps: int) -> None:
    h = await build(pathlib.Path(tempfile.mkdtemp()))
    from homeassistant.components.conversation.agent_manager import get_agent_manager
    cache = get_agent_manager(h.hass).default_agent._intent_cache      # bench only: private, to time first hearings
    for group in SENTENCES.values():                                     # warm up: load intents, build the gazetteer
        for text in group:
            await pipeline_say(h, text, ARCH_A)
            await pipeline_say(h, text, ARCH_B)
    rows, times = [], {ARCH_A: [], ARCH_B: []}
    for category, group in SENTENCES.items():
        for text in group:
            row = {"category": category, "text": text}
            for i in range(reps):
                for arch in ((ARCH_A, ARCH_B) if i % 2 == 0 else (ARCH_B, ARCH_A)):   # alternate who goes first
                    cache.clear()
                    n = len(h.calls)
                    out = await pipeline_say(h, text, arch)
                    times[arch].append(out["ms"])
                    row.setdefault(arch, {"ms": []})["ms"].append(out["ms"])
                    row[arch].update(speech=out["speech"], error_code=out["error_code"],
                                     processed_locally=out.get("processed_locally"),
                                     calls=[f"{d}.{s} {','.join(e) if isinstance(e, list) else e}"
                                            for d, s, e in h.calls[n:]])
            for arch in (ARCH_A, ARCH_B):
                ms = row[arch].pop("ms")
                row[arch]["median_ms"] = round(statistics.median(ms), 2)
                row[arch]["p95_ms"] = round(pct(ms, 95), 2)
            row["same_actions"] = row[ARCH_A]["calls"] == row[ARCH_B]["calls"]
            row["same_speech"] = row[ARCH_A]["speech"] == row[ARCH_B]["speech"]
            rows.append(row)
    summary = {arch: {"runs": len(v), "median_ms": round(statistics.median(v), 2), "p95_ms": round(pct(v, 95), 2)}
               for arch, v in times.items()}
    print(json.dumps({"reps": reps, "summary": summary, "rows": rows}, indent=1))
    await stop(h)


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 20))
