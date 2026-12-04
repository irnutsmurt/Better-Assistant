"""Voice diagnostics: turn one Assist pipeline run (its debug events) and this agent's own record of the
request into a short, private summary. Pure: no Home Assistant imports.

What a summary keeps by default: when, which speaker, how long each stage took, which of our paths answered,
the intent, the entities it acted on and whether each call worked, and what kind of failure it was.
What it never keeps unless the owner turns on "keep what was said": the words heard and the reply.
A request that carried or answered a passphrase never keeps its words, whatever the setting."""
from __future__ import annotations

import datetime as dt
from typing import Any

# which part of this agent answered (set while handling the request)
PATHS = {
    "ringing": "Alarm ringing",
    "passphrase": "Passphrase answer",
    "training": "Voice training",
    "heard": "What did you hear",
    "native": "Home Assistant's commands",
    "native_loose": "Home Assistant (near-miss or list)",
    "explained": "Home Assistant explained",
    "refused": "Refused (sensitive device)",
    "clarify": "Asked which one",
    "missing": "This home doesn't have that",
    "sentence": "Our sentences",
    "compound": "Several commands",
    "local": "Offline answer",
    "tidied": "Home Assistant (after clean-up)",
    "keywords": "Our keyword fallback",
    "guard": "Not understood (guard)",
    "command": "Not understood (command)",
    "web": "Web search",
    "empty": "Nothing heard",
}

# what went wrong, in the order a voice request can fail
OUTCOMES = {
    "ok": "Worked",
    "duplicate": "Another speaker took it",
    "no_speech": "Nothing heard",
    "stt_failed": "Speech-to-text failed",
    "no_match": "Not understood",
    "native": "Home Assistant answered",
    "action_failed": "Device didn't respond",
    "agent_error": "Answered with an error",
    "tts_failed": "Reply couldn't be spoken",
    "error": "Failed",
}


def _ts(value: Any) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _ms(start: dt.datetime | None, end: dt.datetime | None) -> int | None:
    if start is None or end is None:
        return None
    return max(0, round((end - start).total_seconds() * 1000))


def summarize_run(events: list[dict], keep_text: bool = False) -> dict:
    """One pipeline run's debug events -> {started, satellite_id, device_id, conversation_id, stages, ...}.

    `events` are dicts with "type", "timestamp" (ISO) and "data", as Home Assistant's pipeline debug keeps them.
    Stages are in milliseconds: listening (speech start to end, from the audio), stt (end of speech to text),
    understand (intent start to end: matching plus acting), reply (TTS start to end) and total (run start to end).
    """
    first: dict[str, dict] = {}
    for e in events:
        first.setdefault(str(e.get("type")), e)

    def when(kind: str) -> dt.datetime | None:
        return _ts(first[kind].get("timestamp")) if kind in first else None

    def data(kind: str) -> dict:
        return (first.get(kind) or {}).get("data") or {}

    vad_start, vad_end = data("stt-vad-start").get("timestamp"), data("stt-vad-end").get("timestamp")
    listening = vad_end - vad_start if isinstance(vad_start, int) and isinstance(vad_end, int) else None
    stt_from = when("stt-vad-end") or when("stt-start")
    start, end = when("run-start"), when("run-end")
    last = _ts(events[-1].get("timestamp")) if events else None
    intent = data("intent-start")
    output = data("intent-end").get("intent_output") or {}
    response = output.get("response") or {}
    error = data("error")

    summary: dict[str, Any] = {
        "started": (start or when("stt-start")).isoformat() if (start or when("stt-start")) else None,
        "intent_at": when("intent-start").isoformat() if when("intent-start") else None,
        "satellite_id": intent.get("satellite_id"),
        "device_id": intent.get("device_id"),
        "conversation_id": intent.get("conversation_id") or output.get("conversation_id"),
        "agent": intent.get("engine"),
        "processed_locally": data("intent-end").get("processed_locally"),
        "continue_conversation": bool(output.get("continue_conversation")),
        "response_type": response.get("response_type"),
        "error_code": error.get("code") or ((response.get("data") or {}).get("code")
                                            if response.get("response_type") == "error" else None),
        "stages": {
            "listening": listening,
            "stt": _ms(stt_from, when("stt-end")),
            "understand": _ms(when("intent-start"), when("intent-end")),
            "reply": _ms(when("tts-start"), when("tts-end")),
            "total": _ms(start, end or last),
        },
        "heard_nothing": "stt-end" in first and not (data("stt-end").get("stt_output") or {}).get("text"),
    }
    if keep_text:
        summary["heard"] = (data("stt-end").get("stt_output") or {}).get("text") or intent.get("intent_input")
        summary["said"] = data("tts-start").get("tts_input")
    return summary


def classify(run: dict | None, record: dict | None) -> str:
    """The failure class of one request, from the pipeline run and/or our own record of it."""
    code = (run or {}).get("error_code") or ""
    if code == "duplicate_wake_up_detected":
        return "duplicate"
    if code in ("stt-no-text-recognized", "stt-stream-failed") or (run or {}).get("heard_nothing"):
        return "no_speech" if code != "stt-stream-failed" else "stt_failed"
    if code.startswith("stt"):
        return "stt_failed"
    if code.startswith("tts"):
        return "tts_failed"
    if record is None:
        if run and run.get("processed_locally"):
            return "native"
        if code in ("no_intent_match", "no_valid_targets"):
            return "no_match"
        return "error" if code else ("ok" if run else "error")
    if any(not c.get("ok") for c in record.get("calls") or []):
        return "action_failed"
    if record.get("path") in ("guard", "command", "empty"):
        return "no_match"
    if record.get("is_error"):
        return "agent_error"
    if code:
        return "error"
    return "ok"


def _distance(run: dict, record: dict) -> float | None:
    """Seconds between the run handing the text to an agent and our record starting, or None if they can't be
    the same request: another conversation or speaker, or too far apart. A voice request reaches us within a
    second of the run's intent step; requests a few seconds apart on one speaker must not be confused."""
    same_cid = bool(run.get("conversation_id")) and run.get("conversation_id") == record.get("conversation_id")
    same_place = (bool(run.get("device_id")) and run.get("device_id") == record.get("device_id")) or \
                 (bool(run.get("satellite_id")) and run.get("satellite_id") == record.get("satellite"))
    if not (same_cid or same_place):
        return None
    a, b = _ts(run.get("intent_at") or run.get("started")), _ts(record.get("at"))
    if a is None or b is None:
        return None
    gap = abs((b - a).total_seconds())
    return gap if gap <= (3.0 if run.get("intent_at") else 30.0) else None


def matches(run: dict, record: dict) -> bool:
    """Whether our record belongs to this pipeline run."""
    return _distance(run, record) is not None


def merge(runs: list[dict], records: list[dict], keep_text: bool = False) -> list[dict]:
    """Rows for the diagnostics table, newest first: each run with the record it matches (same conversation
    first, else the closest in time), plus records that came without a run (typed in the app, or a phone)."""
    pairs = []
    for ri, run in enumerate(runs):
        for i, r in enumerate(records):
            gap = _distance(run, r)
            if gap is not None:
                same_cid = bool(run.get("conversation_id")) and run.get("conversation_id") == r.get("conversation_id")
                pairs.append((not same_cid, gap, ri, i))
    taken_runs: dict[int, int] = {}
    used: set[int] = set()
    for _, _, ri, i in sorted(pairs):
        if ri not in taken_runs and i not in used:
            taken_runs[ri] = i
            used.add(i)
    rows = [_row(run, records[taken_runs[ri]] if ri in taken_runs else None, keep_text) for ri, run in enumerate(runs)]
    rows += [_row(None, r, keep_text) for i, r in enumerate(records) if i not in used]
    rows.sort(key=lambda r: r["at"] or "", reverse=True)
    return rows


def _row(run: dict | None, rec: dict | None, keep_text: bool) -> dict:
    rec = rec or {}
    run = run or {}
    outcome = classify(run or None, rec or None)
    stages = dict(run.get("stages") or {})
    if rec.get("handled_ms") is not None:
        stages["ours"] = rec["handled_ms"]
    if run.get("spoken_ms") is not None:
        stages["spoken"] = run["spoken_ms"]
    row = {
        "at": run.get("started") or rec.get("at"),
        "satellite": run.get("satellite_id") or rec.get("satellite"),
        "path": rec.get("path") or ("native" if run.get("processed_locally") else None),
        "path_name": PATHS.get(rec.get("path") or "", "Home Assistant" if run.get("processed_locally") else ""),
        "intent": rec.get("intent"),
        "calls": rec.get("calls") or [],
        "follow_up": bool(run.get("continue_conversation") or rec.get("follow_up")),
        "outcome": outcome,
        "outcome_name": OUTCOMES[outcome],
        "error_code": run.get("error_code"),
        "stages": stages,
    }
    if keep_text and not rec.get("secret"):
        row["heard"] = run.get("heard") or rec.get("heard")
        row["said"] = run.get("said") or rec.get("said")
    return row
