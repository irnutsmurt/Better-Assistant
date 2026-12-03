"""Voice diagnostics (off unless the owner turns it on): what happened to each recent voice request.

Two sources, kept in memory only (gone on restart, last 50 of each):
- our own record of each request this agent handled: which path answered, the intent, the entities it acted
  on and whether each call worked, how long we took. Collected through a context variable, so requests from
  two speakers at once keep separate records.
- Home Assistant's pipeline debug runs, for the stage timings (listening, speech-to-text, understanding,
  reply) and for the requests that never reached us (nothing heard, another speaker took it, answered by
  Home Assistant itself). Home Assistant has no public API for these, so `_pipeline_runs` reads its debug
  store defensively: if the layout ever changes it returns nothing and the table just lacks timings.

Words are never kept unless "keep what was said" is on, and never for a passphrase request."""
from __future__ import annotations

import contextvars
import datetime as dt
import logging
import time
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .core.diag import matches, merge, summarize_run

_LOGGER = logging.getLogger(__name__)
KEEP = 50
_TRACE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("better_assistant_trace", default=None)


# ------------------------------------------------------------------ the request being handled
def note(**fields: Any) -> None:
    """Add to the current request's record (no-op when diagnostics are off or outside a request)."""
    trace = _TRACE.get()
    if trace is not None:
        for key, value in fields.items():
            if key == "path" and trace.get("path"):          # the first path that answered wins
                continue
            trace[key] = value


def note_call(domain: str, service: str, data: dict, ok: bool) -> None:
    trace = _TRACE.get()
    if trace is None:
        return
    eids = data.get("entity_id")
    eids = [eids] if isinstance(eids, str) else list(eids or [])
    if domain in ("notify", "tts", "assist_satellite"):          # speaking and messaging aren't "acting on" things
        return
    trace.setdefault("calls", []).append({"service": f"{domain}.{service}", "entities": eids, "ok": ok})


# ------------------------------------------------------------------ Home Assistant's pipeline debug store
def _pipeline_runs(hass: HomeAssistant) -> list[tuple[str, str, list[dict]]] | None:
    """[(pipeline id, run id, events as dicts)] from Assist's debug store, or None if it isn't readable.

    Not a public API (checked against 2026.11.3: hass.data["assist_pipeline"].pipeline_debug is
    {pipeline id: {run id: PipelineRunDebug(events=[PipelineEvent(type, data, timestamp)])}}).
    """
    try:
        store = getattr(hass.data.get("assist_pipeline"), "pipeline_debug", None)
        if not isinstance(store, Mapping):
            return None
        out = []
        for pipeline_id, runs in list(store.items()):
            if not isinstance(runs, Mapping):
                return None
            for run_id, run in list(runs.items()):
                events = getattr(run, "events", None)
                if not isinstance(events, list):
                    return None
                out.append((str(pipeline_id), str(run_id),
                            [{"type": str(getattr(e, "type", "")), "timestamp": getattr(e, "timestamp", None),
                              "data": dict(getattr(e, "data", None) or {})} for e in list(events)]))
        return out
    except Exception:  # noqa: BLE001 - a changed internal layout must never break a voice request
        _LOGGER.debug("Assist pipeline debug store not readable", exc_info=True)
        return None


class VoiceDiagnostics:
    """Lives as long as the config entry. `enabled` and `keep_text` follow the options."""

    def __init__(self, hass: HomeAssistant, on_change: Callable[[], None] | None = None) -> None:
        self.hass = hass
        self._on_change = on_change
        self.enabled = False
        self.keep_text = False
        self.records: deque[dict] = deque(maxlen=KEEP)
        self.runs: dict[str, dict] = {}                      # run id -> summary, oldest first
        self.readable: bool | None = None                    # whether the pipeline debug store could be read
        self._seen_records = 0
        self._added = 0                                      # records ever added
        self._unsub_state = None
        self._unsub_later = None

    # ------------------------------------------------------------ switching on and off
    @callback
    def configure(self, enabled: bool, keep_text: bool) -> None:
        if not keep_text:
            for rec in self.records:
                rec.pop("heard", None)
                rec.pop("said", None)
            for run in self.runs.values():
                run.pop("heard", None)
                run.pop("said", None)
        self.enabled, self.keep_text = enabled, keep_text
        if enabled and self._unsub_state is None:
            self._unsub_state = self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._state_changed,
                                                           event_filter=self._is_satellite_idle)
        elif not enabled:
            self.stop()
            self.records.clear()
            self.runs.clear()

    @callback
    def stop(self) -> None:
        if self._unsub_state:
            self._unsub_state()
            self._unsub_state = None
        if self._unsub_later:
            self._unsub_later()
            self._unsub_later = None

    # ------------------------------------------------------------ our side of a request
    def begin(self, user_input) -> contextvars.Token | None:
        if not self.enabled:
            return None
        return _TRACE.set({"at": dt_util.utcnow().isoformat(), "t0": time.monotonic(),
                           "satellite": getattr(user_input, "satellite_id", None),
                           "device_id": user_input.device_id, "conversation_id": user_input.conversation_id})

    def finish(self, token: contextvars.Token | None, *, heard: str, said: str, is_error: bool,
               follow_up: bool, conversation_id: str | None) -> None:
        if token is None:
            return
        trace = _TRACE.get() or {}
        _TRACE.reset(token)
        trace["handled_ms"] = round((time.monotonic() - trace.pop("t0")) * 1000)
        trace.update(is_error=is_error, follow_up=follow_up,
                     conversation_id=conversation_id or trace.get("conversation_id"))
        if self.keep_text and not trace.get("secret"):
            trace.update(heard=heard, said=said)
        self.records.append(trace)
        self._added += 1
        self._harvest_soon()

    # ------------------------------------------------------------ pipeline runs
    @staticmethod
    @callback
    def _is_satellite_idle(event_data) -> bool:
        new = event_data.get("new_state")
        return bool(new and new.domain == "assist_satellite" and new.state == "idle")

    @callback
    def _state_changed(self, event: Event) -> None:
        old = event.data.get("old_state")
        if old is not None and old.state == "responding":            # the reply finished playing
            self._mark_spoken(event.data["entity_id"], event.time_fired)
        self._harvest_soon()

    @callback
    def _mark_spoken(self, satellite: str, at: dt.datetime) -> None:
        for run in reversed(self.runs.values()):
            if run.get("satellite_id") == satellite:
                if run.get("spoken_ms") is None and run.get("reply_end"):
                    end = dt.datetime.fromisoformat(run["reply_end"])
                    run["spoken_ms"] = max(0, round((at - end).total_seconds() * 1000))
                return

    @callback
    def _harvest_soon(self) -> None:
        if self._unsub_later is None and self.enabled:
            self._unsub_later = async_call_later(self.hass, 2, self._harvest_cb)

    @callback
    def _harvest_cb(self, _now) -> None:
        self._unsub_later = None
        self.harvest()

    @callback
    def harvest(self) -> None:
        """Copy summaries of finished pipeline runs out of Assist's debug store (it keeps only 10)."""
        runs = _pipeline_runs(self.hass)
        self.readable = runs is not None
        changed = self._added != self._seen_records
        self._seen_records = self._added
        known = set(self.runs)
        for pipeline_id, run_id, events in runs or []:
            if run_id in self.runs or not events or events[-1]["type"] not in ("run-end", "error"):
                continue
            summary = summarize_run(events, self.keep_text)
            summary["pipeline_id"] = pipeline_id
            tts_end = next((e["timestamp"] for e in events if e["type"] == "tts-end"), None)
            summary["reply_end"] = tts_end
            if any(r.get("secret") and matches(summary, r) for r in self.records):
                summary.pop("heard", None)
                summary.pop("said", None)
            self.runs[run_id] = summary
        while len(self.runs) > KEEP:
            self.runs.pop(next(iter(self.runs)))
        if self._on_change and (changed or set(self.runs) != known):
            self._on_change()

    # ------------------------------------------------------------ the table
    def rows(self) -> list[dict]:
        if self.enabled:
            self.harvest()
        return merge(list(self.runs.values()), list(self.records), self.keep_text)
