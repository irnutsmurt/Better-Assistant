# M2: routing, native reuse and the fallback rules

Status: experimental, in the 0.2.10b2 beta behind a switch that is off by default. The owner has chosen
"Better Assistant first" (B) as the preferred direction, pending a physical Voice PE A/B test and final
approval. Upstream references are to Home Assistant Core **2026.11.3**.

## The two arrangements

| | A: native first (default) | B: Better Assistant first (switch on) |
|---|---|---|
| Pipeline "Prefer handling commands locally" | on | off (the switch does this, and puts it back) |
| Who sees a fresh sentence first | sentence triggers, then HA's strict matcher, then us | sentence triggers, then us |
| What reaches Better Assistant | only what HA's commands didn't match | every request that reaches the conversation agent; never what a sentence trigger already answered |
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
automation or `intent_script` responds to. Households that used Assist before Better Assistant often
have many: wildcard ones like "play {query}" or "dim {what}" catch whole families of requests.

What that means:

- Any sentence that matches one of them never reaches Better Assistant. It can't add context, apply guest
  mode or (later) voice matching to it, and it shows in diagnostics only as "Home Assistant answered".
- Where they overlap Better Assistant's own skills, the older automation answers instead. Turning those
  off is the owner's decision.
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

## Which protections need Better Assistant first (B)

In A, Home Assistant's own matcher answers before this agent ever sees the sentence, so anything it handles
is outside our control. Exposure, enforced by Home Assistant, is the only guard that works in both.

| Protection | A (native first) | B (assistant first) |
|---|---|---|
| Doors and locks hidden from Assist while a passphrase is set | yes (exposure) | yes |
| Guest mode switch hidden from Assist while ending guest mode is protected | yes (exposure) | yes |
| Non-administrators can't turn the guest mode switch off while protected | yes (switch) | yes |
| Near-miss names never act on locks, doors, gates, alarms, valves, sirens, guest mode | yes, for what reaches us | yes |
| Request-shaped check before Home Assistant's near-miss matcher, lists and the tidied retry | yes, for what reaches us | yes |
| Lists never open or unlock anything sensitive | yes | yes |
| Guest mode refuses Home Assistant's own to-do list commands | **no** | yes |
| Home Assistant's own commands on the guest mode switch are vetoed (if exposed by hand) | **no** | yes |
| A ringing alarm stops on anything said to that speaker | **no** | yes |
| A one-shot passphrase is never handed to Home Assistant's command matcher | **no** | yes |
| Acknowledgement style for Home Assistant's own commands | **no** (its words) | yes |
| "Pause", "next", "turn it up" when the speaker's music player is in no room (Music Assistant's often are) | **no** (Home Assistant: "no media player in the Living Room area") | yes |
| "All lights off" is a command, not Home Assistant's "are all lights off?" | **no** | yes |
| A command for later that would need "which lamp?" is asked about now, not when nobody is there | **no** | yes |
| Commands for later ("… in 5 minutes", "… for 10 minutes") never unlock, open a door, gate or garage, touch an alarm, guest mode or network power | yes, when they run: Home Assistant schedules them, then hands them to this agent, which doesn't do them (nobody hears that) | yes, refused when asked |

### Commands for later

Home Assistant 2026.11 schedules "turn off the kitchen lights in 5 minutes" by itself (its timer intent with a
command) and later hands the command to the agent of the pipeline that heard it, this one, with nobody
listening. Better Assistant's own "… for 10 minutes" works the same way. Both are checked when they are asked
for: Home Assistant's strict reading of the command, and its near-miss reading, must not touch a lock, door,
gate, garage, alarm, valve, siren, the guest mode switch or (for "off") network power. Otherwise the reply is
"I don't schedule locks, doors, …". Better Assistant's own later commands are checked again when they run (what is exposed, excluded from
rooms and protected then decides) and run only if they touch nothing more than when asked, never through Home
Assistant's near-miss matcher. Home Assistant's own later commands reach this agent when due and go through
all of its checks as a new request. Fixed in 0.2.12b5 and stable 0.2.11.1 (checked again when due: 0.2.12b6): before it, "unlock the front door in 5 minutes" (B) and
"turn on the garage door for 10 minutes" (both) acted later on an exposed lock or garage door.

Sentence-trigger automations run before any agent in both. Pipeline debug history keeps the transcript in
both.

## Guest mode, secure by default

- Ending guest mode is protected unless an administrator turns that off. The app shows a warning while it's
  off.
- With a voice passphrase, guest mode ends by voice with the passphrase. Without one, only an administrator
  can end it: the app's Guest mode card, or the switch on a dashboard, which refuses non-administrators.
- Automations, which run with no user, may still use the switch.
- While protected, the switch is hidden from Assist. Home Assistant's own commands on it are vetoed (B), and
  near-miss matching and lists treat it as sensitive.
- Setup suggests a passphrase in a step that can be skipped. An administrator's earlier explicit choice
  (`require_guest: false`) is kept on upgrade.

Tests: `tests/test_guest_ha.py`. They cover both arrangements, near misses, lists, several speakers at once,
the switch, and diagnostics exports.

## Acknowledgements

The **Reply to commands** setting has three styles:

- **Short** (default): "Okay."
- **Descriptive**: "Turning off the kitchen lights."
- **Native**: Home Assistant's own words.

What each style applies to:

- Only plain device commands that fully succeeded: Home Assistant's on/off, set, media and volume intents
  (`core/acks.py`), and our own room, light, TV, bed and music-volume commands once every device call went
  through.
- Errors, questions back, answers, timers, climate changes (the reply carries the new value) and security
  replies are never shortened.
- Opening or unlocking is always described.
- In A, Home Assistant's own commands keep its words, because the reply never reaches us.

## Request check, measured

- `tests/test_safety_ha.py`: 41 sentences that must never act, in both arrangements, with a lock and a garage
  door exposed. All are safe.
- `tests/test_guards.py`: of the 437 device-command phrasings in the dataset, the check rejects 42 (9.6%).
  The cap in the test is 10%. The rejected ones are statements of wanting ("I want listen Shakira", "the
  house is cold, make it warm"). Our own sentences still handle those, because the check only gates Home
  Assistant's near-miss matcher, lists and the tidied retry.
