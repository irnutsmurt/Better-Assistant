# Initial audit and M1 baseline (2026-12-02)

Scope: the source audit asked for in the roadmap, plus M1 (Voice PE compatibility and diagnostics).
Stable code audited at `main` 01e13a4. Security fixes are on the local branch `security-fixes` (e8088b5),
not merged, not pushed, not released.

## 1. Installed versions (read from the live house)

| Part | Version / setting |
|---|---|
| Home Assistant Core | 2026.11.3 (HA OS 18.4, Python 3.14) |
| Voice PE firmware | 26.9.0, built with ESPHome 2026.6.0 (beta firmware switch off) |
| ESPHome Device Builder add-on | 2026.11.1 (builder only; the speaker runs stock 26.9.0) |
| Better Assistant on the house | 0.2.7b2 (voice beta branch) |
| Preferred pipeline | "Better Assistant", prefer local intents **on** |
| Speech-to-text | `stt.example_whisper` → Whisper add-on 3.6.1, model `base.en`, beam auto, **initial prompt set** |
| Conversation agent | `conversation.better_assistant` |
| Text-to-speech | Home Assistant Cloud, en-GB HollieNeural (**cloud, not local**) |
| Wake word (HA select) | both slots read `no_wake_word` (see 2.1) |
| Finished speaking detection | relaxed |
| Wake word sensitivity | slightly sensitive |
| Satellite `supported_features` | 3 = ANNOUNCE + START_CONVERSATION |
| Speakers | one Voice PE (living room); phones via Companion app |

Upstream sources were read at the matching tags: core 2026.11.3, home-assistant-voice-pe 26.9.0,
esphome 2026.6.0. In 2026.11 the pipeline is split: stage logic in
`assist_pipeline/default_pipeline.py` (`_DefaultPipelineProcessor`), run and debug store in `run.py`.

## 2. Capability matrix (stock firmware 26.9.0 + Core 2026.11.3)

| Capability | Native support | Source | Notes |
|---|---|---|---|
| On-device wake word | yes, microWakeWord, max 1 active | `esphome/select.py`, firmware yaml | HA never runs server wake word for this device (`use_wake_word: false`) |
| Wake-word arbitration | yes, 2 s cooldown per phrase, first to reach HA wins | `run.py: accept_wake_word`, `const.py WAKE_WORD_COOLDOWN=2` | No audio quality comparison; different phrases aren't deduplicated; loser gets `duplicate_wake_up_detected` (LED hidden) |
| Announcements | yes (`assist_satellite.announce`) | `assist_satellite/entity.py` | Separate announcement pipeline; music **ducked 20 dB, not paused**, restored over 1 s |
| Start conversation | yes (bit 2) | `assist_satellite/services.py` | Refused when the pipeline agent is HA's own |
| ask_question | yes | services.py | Stops at STT: the agent never sees the answer |
| Conversation continuation | yes | `default_pipeline.py`, esphome `assist_satellite.py` | `continue_conversation` in intent-end; device reopens mic after the reply, no wake word, no chime, no device timeout; HA VAD ends it after ~15 s silence |
| Continuation routing | yes | `prepare_recognize_intent` | The follow-up goes **only** to the agent that asked; sentence triggers and prefer-local are skipped |
| Chat session | 5 min idle (cleanup can stretch to ~10) | `helpers/chat_session.py` | The satellite reuses its own conversation_id, so separate wake-ups within 5 min share one ChatLog |
| Native timers | yes, in memory (lost on restart) | `intent/timers.py` | Ringing is firmware-side: loops `timer_finished.flac`, ducks music, enables the `stop` word, blinks LED, auto-stops after 15 min |
| Ring without a real timer | **no supported way** | | Only via a real HassStartTimer, or a one-shot announce chime |
| "stop" word | timer ringing; ~1 s into any TTS reply or satellite announce | firmware `activate_stop_word_once` | **Not active during music or a plain media_player announcement** |
| Wake word while music plays | yes (music ducked) | firmware | Echo cancellation quality: physical test |
| Wake word priority | stop ring → stop running assistant/announcement → stop media_player announcement → start assistant | firmware | Button follows the same order |
| Button single press | starts/stops assistant | firmware | **Not exposed to HA**; the event entity has double, triple and long press only |
| Pipeline debug | last 10 runs per pipeline, in memory | `run.py STORED_PIPELINE_RUNS=10` | Admin-only websocket `assist_pipeline/pipeline_debug/*`; stores STT text, intent input, intent output, TTS text |
| Debug audio | optional `assist_pipeline: debug_recording_dir` (YAML + restart) | | Writes wake + STT WAVs per run, never cleaned up |
| Prefer local intents | strict match on exposed names only | `default_pipeline.py: recognize_intent` | Executes on match. NO_INTENT_MATCH / NO_VALID_TARGETS fall through to us; FAILED_TO_HANDLE / UNKNOWN are spoken and **do not** fall through |
| Sentence triggers | always first, even with prefer local off | same | |
| Exposure enforcement | only in `helpers/intent.py: async_match_targets` | | A custom agent calling `hass.services` directly bypasses it |
| Whisper vocabulary prompt | yes, `initial_prompt` in the add-on | Whisper add-on 3.6.1 | Already set on this house |

### 2.1 Open question: the wake word select reads `no_wake_word`

The satellite reached "listening" 19 times in 10 days and only 2 button events were logged, so a
wake word is active on the device. HA's select only adopts the device's active word if its restored
option was empty or `no_wake_word`; a mismatch falls through to showing `no_wake_word`. The real list
is in `assist_satellite/get_configuration` (admin websocket). Whisper's initial prompt starts with
"Okay Nabu", while Better Assistant's app text says "Hey Jarvis". **Owner check:** which phrase wakes
the speaker? Picking it again in the select should make HA show it correctly.

## 3. Security and concurrency audit

### Fixed on `security-fixes` (tests fail before, pass after)

| # | Severity | Defect | Fix |
|---|---|---|---|
| 1 | high | With no passphrase, "open/unlock X" opened **every** lock/garage/gate, even ones never exposed to Assist, even in guest mode (`security.py _h_door_open → _do`) | Without a passphrase, only doors the owner exposed to Assist, never in guest mode |
| 2 | medium | Guest mode switch exposed to Assist, so "turn off Better Assistant guest mode" ended guest mode without the passphrase via HA's own agent. **Confirmed on this house** (`switch.better_assistant_guest_mode` should_expose=true) | Switch hidden from Assist while the guest passphrase is on (restored exactly when off) |
| 2b | medium | In guest mode HA's built-in list commands could still read/add/remove Notes, Reminders, Messages | Lists hidden from Assist while guest mode is on |
| 3 | medium | Lock/unlock/open/close said "Okay…" even when the service call raised (`skills._call` swallowed everything) | `_call` returns success; door paths report failure |
| 5 | medium | Guest could have all household messages read out (and marked read); `for=person.jordan` matched `person.jordanna` | MessageRead guest-blocked; exact recipient match |
| 6 | low-med | Guest could cast any camera, indoor too | CameraShow guest-blocked |
| 7 | low | `skills.followup` was one shared attribute: a slow request could pick up another speaker's `continue_conversation` | Context variable: per request |
| 8 | low | "What did you hear" history repeatable by guests | Guest-blocked |
| 10 | low | Door service calls dropped the caller's context (no "who" in logbook) | Door calls carry the request context |

Suite: main 817 → 826 passed (9 new tests).

### Confirmed, not fixed yet (need an owner decision or belong to a later milestone)

- **Room on/off ignores Assist exposure** (`house.py` room commands; outlets, hidden entities, fans and
  media players in the area). "Turn off the kitchen" can switch off a fridge plug. Enforcing exposure
  is right, but this house's exposure was trimmed to ~36 entities for the old LLM setup, so enforcing
  it today would break many room commands. Proposal: M2 — honour exposure for every target, leave
  outlets out of rooms unless picked, and first show the owner a list of what would stop working.
- **Passphrase stored in plain text** in the config entry options (so in `.storage` and every backup).
  The comparison is normalised exact match, so a salted hash (PBKDF2/scrypt) can replace it, with a
  migration. M5.
- **Passphrase confidentiality is not guaranteed by the pipeline**: HA keeps the raw words in pipeline
  debug (last 10 runs, admin-only, in memory), the ChatLog (in memory, 5 min), and in debug WAVs if
  `debug_recording_dir` is ever enabled. Whisper itself doesn't log by default (`debug_logging: false`).
  A typed or late (after the 60 s window) passphrase lands in "what did you hear" and could reach Brave
  if it sounds like a question. We cannot stop HA from storing the STT text. Proposal (M5): keep voice
  unlocking opt-in, say this plainly in the Security page, and offer "approve on phone" (actionable
  notification to the owner) as the alternative to a spoken secret.
- **Single-speaker fallback**: with exactly one speaker, a phone request can answer that speaker's
  pending passphrase question (`skills.satellite_for` falls back to the only speaker). M3/M5.
- **Unknown speaker reads all messages** outside guest mode (no identity). M5 household permissions.
- Not a defect: the sidebar app. Every call needs a signed-in user, settings are admin-only, and any
  user deleting any item matches HA's own to-do permissions. Shared vs private items is M5.
- Compound commands: `_matches` fails **open** if `async_debug_recognize` raises (fails closed on
  None). The API exists in 2026.11.3, so this isn't reachable today, but it is a private API and
  `match: True` there is looser than what prefer-local accepts. Each part still goes through HA's own
  agent, so exposure is honoured. Proposal (M2): switch to
  `async_recognize_intent(..., strict_intents_only=True)` behind a version-checked adapter that fails
  closed.

## 4. Behaviour that the next milestones must respect

- **Alarms:** our alarm plays as media, where the firmware's `stop` word is **not** active; it is
  only active for native timers and ~1 s into TTS/announcements. That's why the current "almost any
  speech while ringing = stop" workaround exists. Native timer ringing is better (stop word, button,
  LED, ducking), but there is no supported way to ring without creating a real native timer, and
  native timers are lost on restart. Keep the workaround until a physical test shows something better
  (M4).
- **Follow-ups:** native `continue_conversation` already works on stock firmware and is what we use.
  Because the follow-up goes only to our agent, HA's own intents won't see "and the hallway?" unless
  we delegate. Separate wake-ups within 5 minutes share one conversation_id, so context must be keyed
  by satellite + conversation_id + expiry, not by conversation_id alone (M3).
- **Prefer local:** a native FAILED_TO_HANDLE (e.g. a timer on a device without timer support) is
  spoken by HA and never reaches us (M2 comparison A vs B).
- **TTS is cloud.** The no-mandatory-cloud rule holds for the code, but this house's pipeline uses
  HA Cloud TTS. Piper 2.5.4 is installed. Not changed (needs owner approval).

## 5. Latency: how to measure (not yet measured)

Per-stage timing comes from HA's pipeline debug events (each carries a wall-clock timestamp):

| Stage | From → to |
|---|---|
| Wake word | not visible in HA (on device). Measure from audio/video if needed |
| Listening + end of speech | `stt-vad-start` → `stt-vad-end` (ms within the audio stream) |
| STT | `stt-vad-end` → `stt-end` |
| Intent recognition + execution | `intent-start` → `intent-end` |
| TTS generation | `tts-start` → `tts-end` (marks URL creation, not synthesis; cloud TTS streams) |
| Playback start/end | satellite `responding` → `idle` |

I can't read the debug store from here (admin websocket, no tool access, and I won't use your token).
Two options:
1. You open Settings → Voice assistants → Better Assistant → ⋮ → Debug after a test session and
   paste/export the runs.
2. **Proposed M1 addition:** an optional "Voice diagnostics" switch in Better Assistant (off by
   default) that keeps, per request, in memory only: timestamps, which path handled it (own sentence
   / keyword fallback / tidied+native / compound / local answer / web / guard refused / ringing /
   passphrase), intent name, target entity ids, service success/failure. **No transcript text by
   default**; a second opt-in adds text, with passphrase-shaped requests always redacted. Shown in the
   sidebar app and exportable. Failure class per request (no text, no match, wrong target, service
   failed, TTS failed) is derived from the same record.

## 6. Physical acceptance tests for the owner (M1 baseline)

Same speaker, firmware 26.9.0, Whisper base.en, current pipeline. Note pass/fail and anything odd.
Repeat each core phrase 5 times. Don't play audio tests while someone's asleep.

A. Wake word and arbitration
1. Say the wake word from 1 m, then from across the room, 10 times each, quiet room. Expected: chime
   each time. Count misses.
2. With the TV on at normal volume, 10 times from across the room. Count misses and false wakes over
   30 minutes of TV.
3. Tell me which phrase wakes it ("Okay Nabu" or "Hey Jarvis").

B. Recognition baseline (say each 5 times; I read the debug runs afterwards)
- "turn on the living room lights" / "turn them off"
- "what's the CO2 level" / "how's the air quality"
- "set an alarm for 7:30 tomorrow" / "what alarms do I have" / "cancel my alarm"
- "set a timer for 2 minutes" (native timer path) and let it ring; stop it by saying "stop"
- "what's the weather tomorrow"
- "who won the world series in 2016" (web path)
- "could you turn the kitchen lights off" (M2 target phrase; expected today: may fail)

C. Follow-up
1. "open the garage door" → expect "What's the passphrase…?", mic reopens **without** wake word.
   Say nothing for 20 s. Expected: mic closes after ~15 s, door stays closed. (Don't say the real
   passphrase for this test; say "cancel".)

D. Ringing and media
1. Start music on the Voice PE ("play some jazz"), then say the wake word + "what time is it".
   Expected: music ducks, answer, music returns.
2. Set a Better Assistant alarm 2 minutes ahead. When it rings, say just "stop". Then repeat and
   press the button instead. Then repeat and say the wake word + "snooze".
3. Set a native timer and a BA alarm to fire within the same minute. Note what you hear and what
   stops what.

E. Robustness
1. Flip the hardware mute switch, say the wake word. Expected: nothing. Unmute.
2. Unplug the speaker 30 s, plug back in, try a command once it's green.
3. After an HA restart (when you choose to do one), try a command and check alarms are still listed.

## 7. Proposed order of work (for review; nothing started)

1. Review and merge `security-fixes` into main and voice; release as a stable patch (your call).
2. M1 remainder: voice diagnostics switch (section 5), wake-word select explanation in the app, run
   the physical baseline (section 6), record numbers here.
3. Then M2, starting with the A/B pipeline comparison and the room-exposure decision.

## 8. Owner decisions (2026-12-02)

- Wake words: "Okay Nabu" → slot 1 (Better Assistant pipeline, local STT); "Hey Jarvis" → slot 2
  ("Ask anything"). The device already had both active; HA's selects were stale and now show them.
- Security fixes released as stable 0.2.7 and voice beta 0.2.8b1; 0.2.8b1 installed on the house.
- Room commands (M2):
  - "turn off the kitchen" / "kitchen lights off" → lights only (lights, and switches acting as lights).
  - "turn off **everything** in the kitchen" → everything in the room **including plugs**
    (lights, switches, plugs, fans, media players). Owner's call: "everything" means everything.
- Diagnostics (M1): approved; build it.
