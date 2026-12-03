# M2: routing, native reuse and the fallback rules

Status: experimental, in the 0.2.10b2 beta behind a switch that is off by default. The owner has chosen
"Better Assistant first" (B) as the preferred direction, pending a physical Voice PE A/B test and final
approval. Upstream references are to Home Assistant Core **2026.11.3**.

## The two arrangements

| | A: native first (default) | B: Better Assistant first (switch on) |
|---|---|---|
| Pipeline "Prefer handling commands locally" | on | off (the switch does this, and puts it back) |
| Who sees a fresh sentence first | sentence triggers, then HA's strict matcher, then us | sentence triggers, then us |
| How HA's commands run | the pipeline calls `conversation.async_handle_intents` | we call the same function |

`assist_pipeline/default_pipeline.py` 757–797: sentence triggers first, then (prefer local) strict intents,
then the pipeline's agent. 843–856 and 1160–1166: the chime replaces speech only when
`agent_id == HOME_ASSISTANT_AGENT`, so B gives a spoken reply instead; the owner accepted this and no
workaround is attempted.

## Sentence triggers run before Better Assistant, in both arrangements

The pipeline runs `conversation.async_handle_sentence_triggers` before any agent other than Home
Assistant's, unconditionally (`default_pipeline.py` 757–770). The only exception is a **follow-up turn**:
when an agent asked a question and set `continue_conversation`, the next turn goes to that agent alone
(`_intent_agent_only`, 535–549) and triggers are skipped.

Which ones: every automation with a `conversation` trigger, and every custom sentence that an
automation or `intent_script` responds to. Households that used Assist before Better Assistant often have many such automations.

What that means:

- Any sentence that matches one of them never reaches Better Assistant. It can't add context, apply guest
  mode or (later) voice matching to it, and it shows in diagnostics only as "Home Assistant answered".
- Several of them overlap Better Assistant's own skills (reminders, music, notes, room on/off, guest mode,
  messages), so the older automation answers instead. Turning those off is the owner's decision. The
  audit is offered, not done.
- A passphrase checked by a sentence-trigger automation is heard there before Better Assistant, in
  either arrangement.
- **For M3 (contextual conversations):** a follow-up Better Assistant asks for is safe from triggers, so
  "Which lamp?" → "the bedroom one" reaches us. A fresh sentence that matches a trigger can't take part
  in a conversation's context. Pronouns ("turn them off") in a fresh sentence reach us only if no
  trigger matches. Triggers can't be pre-empted by any agent through a supported API, so M3 must treat
  them as outside the conversation. Diagnostics shows when one answered.

## Fallback rules (B)

Better Assistant never retries anything with Home Assistant after a failure. Instead, the steps before
anything acts are read-only, and each one fails safe:

1. A pending passphrase question. If it can't be read, the request fails and nothing is handed over.
2. A one-shot passphrase ("…, passphrase …"). Never handed to Home Assistant's matcher.
3. "Is an alarm ringing on this speaker?". If that can't be read, the alarm is treated as not ringing
   (the A behaviour) and the sentence continues.
4. Delegation, with a veto applied before the intent runs: guest mode refuses Home Assistant's list
   intents. If guest mode can't be read, it counts as on.

Once anything has acted (an alarm stopped, Home Assistant's command ran, one of our skills ran), an
exception is a plain failure. Nothing is handed over again, so no action runs twice. Protected doors and
locks stay out of Home Assistant's reach the same way as since 0.2.7: they are hidden from Assist while a
passphrase is set, and Home Assistant enforces exposure in `helpers/intent.py: async_match_targets`.
Tests: `tests/test_routing_ha.py`.

## Reusing Home Assistant 2026.11's gazetteer matcher

`conversation/gazetteer.py` (gazetteer-matcher 1.1.0) reads near-miss names, lists and "it/them". It
runs only when the default agent answers by itself, never on the "prefer local" path. After our own
sentences, compound commands, offline answers and the tidied retry have missed, both arrangements:

1. read what it would do, without acting: `DefaultAgent._gazetteer.async_interpret` (private, behind
   `native.async_understand`; if it moves, the step is skipped);
2. refuse, without acting:
   - in guest mode, its list intents;
   - for any action (not a question) on a sensitive device, a refusal that names the device
     (`core/safety.py`: lock, alarm_control_panel, valve, siren, covers of class garage/door/gate,
     and the protected doors);
3. otherwise let Home Assistant's own agent answer (`conversation.async_converse`, same conversation).

Found while testing: on its own, the gazetteer acts on any sentence it can read as an action. "Why did the
kitchen lights turn off", "did you turn off the TV", "should I turn off the kitchen lights" and "don't turn
off the kitchen lights" all turn things off through Home Assistant's own agent. Better Assistant only offers
it sentences shaped like a request (`core/guards.py: command_shaped`): no question words, no "I/we/you…"
statements and no negations, while "can/could/would/will you …" stays allowed. This is worth reporting
upstream.

Better Assistant's compound commands remain for lists that mix in its own skills. Lists of Home Assistant
commands are checked part by part first; the gazetteer then covers lists the splitter can't parse.

## Home Assistant's own error replies

When Home Assistant's strict matcher understood a command but declined it because the device or room
didn't fit (several called "Lamp", nothing of that kind in the room), Home Assistant's own agent is asked
for its reply. That reply is used if it is `no_valid_targets` or `failed_to_handle`. This call can't act:
the same strict result fails the same way. A gazetteer "ambiguous" refusal is used for sentences that
aren't questions. "I am not aware of any device called two plus two" is never used, because questions
reach the web or offline answers instead.

## What is not protected

A passphrase spoken to a Voice PE is still in speech-to-text's output. Home Assistant keeps that in the
pipeline debug history (the last 10 runs per pipeline, `assist_pipeline` `STORED_PIPELINE_RUNS`), and
with debug logging on, its conversation agent may log the sentence. B only keeps a one-shot passphrase
away from Home Assistant's command matcher. Sentence triggers (above) still see everything.

## Short spoken acknowledgements (investigation, not built yet)

Google Assistant answers a device command with a few words ("Okay, turning off 3 lights", or just
"Okay"). Home Assistant's replies come from the intents' response templates ("Turned off the lights").
In the speaker's own room it plays a chime instead, but only when its own agent answered
(`default_pipeline.py` 843–856).

Supported ways to make the reply configurable:

| Way | Works in | Notes |
|---|---|---|
| Better Assistant rewrites the speech of the response Home Assistant hands back (`IntentResponse.async_set_speech`, public) | B, and A for what reaches us | It has the intent, the targets (`success_results`: names, areas) and the result, so "Okay, turning off the kitchen lights" or "Okay" are both possible. Errors and answers to questions are never shortened. |
| Custom responses in `config/custom_sentences/en/*.yaml` (`responses: intents: HassTurnOff: …`) | A and B | Documented, but means writing into the user's config, applies to every agent, and has no area or count context. Not recommended. |
| Silent reply (empty speech skips TTS) plus a sound | — | Only Home Assistant's agent can use the pipeline's acknowledge sound. Playing one through `assist_satellite.announce` would be a second interaction. Not supported, so not done. |

Proposal for after routing validation: a drop-down **Reply to commands**:
- **Short** ("Okay." / "Okay, 3 lights.")
- **Brief** ("Okay, turning off the kitchen lights.", the default)
- **Home Assistant's wording**

It applies to successful device commands only. Shorter replies also finish speaking sooner. It isn't
built yet, so the A/B speed comparison isn't skewed by reply length.
