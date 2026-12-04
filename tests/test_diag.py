"""Voice diagnostics summaries: stage timings from a pipeline run's debug events, failure classes, and
matching our own record of a request to its run. No words unless asked for, never a passphrase."""
from core.diag import classify, merge, summarize_run

T = "2026-12-02T17:00:{:06.3f}+00:00"


def ev(kind, sec, **data):
    return {"type": kind, "timestamp": T.format(sec), "data": data}


def a_run(text="turn on the lamp", reply="Done", error=None, locally=False, cid="c1", device="d1"):
    events = [
        ev("run-start", 0.0, pipeline="p1"),
        ev("stt-start", 0.01, engine="stt.x"),
        ev("stt-vad-start", 0.3, timestamp=300),
        ev("stt-vad-end", 2.0, timestamp=1900),
        ev("stt-end", 2.4, stt_output={"text": text}),
    ]
    if error:
        return events + [ev("error", 2.5, code=error, message="x"), ev("run-end", 2.5)]
    resp = {"response_type": "action_done", "data": {}}
    return events + [
        ev("intent-start", 2.45, engine="conversation.better_assistant", intent_input=text, conversation_id=cid,
           device_id=device, satellite_id="assist_satellite.hall"),
        ev("intent-end", 2.75, processed_locally=locally,
           intent_output={"response": resp, "conversation_id": cid, "continue_conversation": False}),
        ev("tts-start", 2.76, tts_input=reply),
        ev("tts-end", 2.9, tts_output={"url": "/x"}),
        ev("run-end", 2.9),
    ]


def test_stage_timings():
    s = summarize_run(a_run())["stages"]
    assert s == {"listening": 1600, "stt": 400, "understand": 300, "reply": 140, "total": 2900}


def test_no_words_unless_asked():
    assert "heard" not in summarize_run(a_run()) and "said" not in summarize_run(a_run())
    kept = summarize_run(a_run(), keep_text=True)
    assert kept["heard"] == "turn on the lamp" and kept["said"] == "Done"


def test_failure_classes():
    assert classify(summarize_run(a_run(error="stt-no-text-recognized")), None) == "no_speech"
    assert classify(summarize_run(a_run(error="duplicate_wake_up_detected")), None) == "duplicate"
    assert classify(summarize_run(a_run(error="tts-failed")), None) == "tts_failed"
    assert classify(summarize_run(a_run(locally=True)), None) == "native"
    run = summarize_run(a_run())
    assert classify(run, {"path": "sentence", "calls": [{"ok": False}]}) == "action_failed"
    assert classify(run, {"path": "guard", "is_error": True}) == "no_match"
    assert classify(run, {"path": "sentence", "calls": [{"ok": True}]}) == "ok"
    assert classify(None, {"path": "web"}) == "ok"                       # typed in the app: no run


def test_record_joins_its_run_and_app_requests_stand_alone():
    run = summarize_run(a_run(cid="c1"))
    ours = {"at": T.format(2.46), "conversation_id": "c1", "path": "sentence", "intent": "LightOn",
            "calls": [{"service": "light.turn_on", "entities": ["light.lamp"], "ok": True}], "handled_ms": 12}
    typed = {"at": T.format(50.0), "conversation_id": "c9", "path": "web"}
    rows = merge([run], [ours, typed])
    assert [r["path"] for r in rows] == ["web", "sentence"]               # newest first
    joined = rows[1]
    assert joined["intent"] == "LightOn" and joined["stages"]["ours"] == 12 and joined["outcome"] == "ok"
    assert joined["satellite"] == "assist_satellite.hall"


def test_a_passphrase_request_never_shows_words():
    run = summarize_run(a_run(text="purple monkey", cid="c1"), keep_text=True)
    secret = {"at": T.format(2.46), "conversation_id": "c1", "path": "passphrase", "secret": True}
    row = merge([run], [secret], keep_text=True)[0]
    assert "heard" not in row and "said" not in row


def test_runs_that_never_reached_us_still_show():
    rows = merge([summarize_run(a_run(error="stt-no-text-recognized"))], [])
    assert rows[0]["outcome"] == "no_speech" and rows[0]["path"] is None


def _run_at(offset, text, cid):
    events = a_run(text=text, cid=cid)
    for e in events:
        sec = float(e["timestamp"][17:23]) + offset
        e["timestamp"] = T.format(sec)
    return summarize_run(events, keep_text=True)


def test_requests_seconds_apart_on_one_speaker_keep_their_own_record():
    """Each voice request has its own conversation id; an automation answered the middle one, so it has no
    record of ours. Our records must not slide onto a neighbouring request."""
    runs = [_run_at(0, "what's the temperature in here", "c1"), _run_at(10, "set an alarm for 7", "c2"),
            _run_at(20, "turn on the lamp", "c3")]
    alarm = {"at": T.format(12.46), "conversation_id": "c2", "device_id": "d1", "path": "sentence", "intent": "AlarmSet"}
    lamp = {"at": T.format(22.5), "conversation_id": "c3", "device_id": "d1", "path": "clarify"}
    rows = {r["heard"]: r for r in merge(runs, [alarm, lamp], keep_text=True)}
    assert rows["what's the temperature in here"]["intent"] is None
    assert rows["set an alarm for 7"]["intent"] == "AlarmSet"
    assert rows["turn on the lamp"]["path"] == "clarify"


def test_a_record_without_a_conversation_id_joins_the_closest_run():
    runs = [_run_at(0, "one", None), _run_at(8, "two", None)]
    rec = {"at": T.format(10.5), "device_id": "d1", "path": "sentence", "intent": "Two"}
    rows = {r["heard"]: r for r in merge(runs, [rec], keep_text=True)}
    assert rows["two"]["intent"] == "Two" and rows["one"]["intent"] is None
