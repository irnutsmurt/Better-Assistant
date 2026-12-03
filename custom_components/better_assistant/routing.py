"""Who hears a sentence first (M2, on trial). Off: an Assist pipeline's "Prefer handling commands locally"
runs Home Assistant's commands and this agent gets the rest. On ("hear everything first"): this agent gets
every request that reaches the agent (sentence triggers still run first) and hands Home Assistant's
commands back to it itself (conversation.py, native.py).

The switch is one option; this keeps Better Assistant's own pipelines in step with it, remembering each one's
setting so turning it off puts back exactly what was there. A pipeline that voice training has borrowed is
changed through what training will put back, not underneath it."""
from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant

from .const import OPT_ASSISTANT_FIRST

_LOGGER = logging.getLogger(__name__)


def assistant_first(entry) -> bool:
    return bool(entry.options.get(OPT_ASSISTANT_FIRST))


async def async_apply_routing(hass: HomeAssistant, entry) -> None:
    from homeassistant.components import assist_pipeline  # noqa: PLC0415

    from .voice_setup import our_agent  # noqa: PLC0415

    agent = our_agent(hass, entry.entry_id)
    if not agent:
        return
    on = assistant_first(entry)
    store = entry.runtime_data.store
    saved: dict = store.data.setdefault("routing_saved", {})
    borrowed: dict = store.data.setdefault("vt_borrowed", {})
    for pipeline in assist_pipeline.async_get_pipelines(hass):
        if pipeline.conversation_engine != agent:
            continue
        try:
            if on:
                if pipeline.id not in saved:
                    saved[pipeline.id] = bool(borrowed[pipeline.id][1]) if pipeline.id in borrowed \
                        else bool(pipeline.prefer_local_intents)
                if pipeline.id in borrowed:
                    borrowed[pipeline.id][1] = False
                elif pipeline.prefer_local_intents:
                    await assist_pipeline.async_update_pipeline(hass, pipeline, prefer_local_intents=False)
            elif pipeline.id in saved:
                want = saved.pop(pipeline.id)
                if pipeline.id in borrowed:
                    borrowed[pipeline.id][1] = want
                elif pipeline.prefer_local_intents != want:
                    await assist_pipeline.async_update_pipeline(hass, pipeline, prefer_local_intents=want)
        except Exception:  # noqa: BLE001 - never break setup over this
            _LOGGER.warning("Couldn't set who hears first on the %s voice assistant", pipeline.name, exc_info=True)
    if not on:
        saved.clear()                                        # pipelines deleted meanwhile
    store.changed()
