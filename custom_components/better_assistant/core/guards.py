"""Sentence guards and compound-command splitting. Pure Python, no Home Assistant imports."""
from __future__ import annotations

import re
from collections.abc import Iterable

MIN_WORDS = 4
# Sentences that start like a command are never searched, even when the device name was misheard.
COMMAND_START = re.compile(
    r"^(please )?(turn|switch|set|dim|brighten|open|close|lock|unlock|start|stop|pause|resume|play|skip|"
    r"shut|power|toggle|activate|raise|lower|increase|decrease|change|make|put|run|cancel|mute|unmute|volume)\b")
SHORT_OK = re.compile(r"^(spell|define|convert|how do you spell|what'?s \d|what is \d|\d)")
# Compound commands: "turn off the lamp and play the news" -> each part through Home Assistant's own agent.
SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|and also|and|then|after that)\b\s*", re.I)
VERB = re.compile(r"^((?:please )?(?:turn|switch) (?:on|off)|(?:please )?(?:open|close|lock|unlock|start|stop|pause|dim|brighten))\b", re.I)
# Only question-shaped sentences are searched; a misheard statement gets "didn't catch that".
QUESTION = re.compile(r"^(please |hey |so |um |uh |okay |ok )*(what|what's|whats|who|who's|whom|whose|when|when's|where|"
                      r"where's|why|how|how's|which|is|are|was|were|am|can|could|does|do|did|should|would|will|"
                      r"has|have|had|define|definition|meaning|spell|convert|look up|search|google|tell me|"
                      r"find out|give me|explain|i wonder|any idea)\b|\?\s*$", re.I)


# Questions about the state of the house never go to the web ("what lights are on the house right now"
# found the Empire State Building's lighting schedule).
HOUSE_STATE = re.compile(
    r"\b(lights?|lamps?|tv|television|doors?|locks?|garage|thermostat|fans?|blinds?|windows?)\b.*"
    r"\b(on|off|open|closed|locked|unlocked|playing|right now|left on)\b"
    r"|\b(on|playing|showing)\b.*\b(the|my|our) (tv|television|lights?|lamps?)\b"
    r"|\b(in|on|at) (the|my|our) (house|home)\b", re.I)


# Questions about this household, its people or this assistant: answered here or not at all, never searched
# on the web (they'd send private context to a search engine and get a stranger's answer).
HOUSEHOLD = re.compile(
    r"\b((guests?|visitors?) mode|mode for (visitors|guests)|night mode|mode (of )?night|sleep number|"
    r"my (bed|sleep|side|notes?|calendar|reminders?|alarms?|messages?|timers?|phone|schedule)|"
    r"the (bed|heater|heating|thermostat|cameras?|tv|television|house)\b|with the house|in here|inside now|"
    r"(what|which) (music|song) is playing|who'?s at the (front )?door|which lights|lights? (are |is )?(on|lighted)|"
    r"(what|which)( things?)? (do )?i have|i have (on|next|tomorrow|today|this)|coming up|what('ve| have) i got|"
    r"next thing i have|asked you to remember|told you (to )?remember|keep for me|you keep|"
    r"(are you )?able to do|can you do|you (know|can) (do|make)|(can|should) i ask|ask (to )?you|use you|"
    r"talk(ing)? to you|is speaking|who am i|snooze|stopwatch|timer|it count|did i put|where (did i put|are my|'?s my|is my)|"
    r"too (hot|cold|warm|dark|bright|loud|quiet)\b|remember me|tell (him|her|them)\b|"
    r"(a|my|the) (meeting|appointment)\b)",
    re.I)
# Definitions and general knowledge stay questions even when they contain a room or device name:
# "what is a kitchen island", "how does a garage door opener work", "who is Queen".
GENERAL = re.compile(r"^(what|who)('s| is| are| was| were) (a|an)\b|^(define|definition of|meaning of)\b|"
                     r"^how (does|do) (a|an|the)\b.*\bwork\b|^why (does|do|is|are) (a|an)\b|"
                     r"^what'?s the difference\b|^who (is|are|was|were) [a-z]+( [a-z]+)?$", re.I)
_HOUSE_ANCHOR = re.compile(r"\b(my|our|in here|at home|in the house|turned|switched|open|closed|locked|unlocked|"
                           r"temperature|humidity|battery|playing|mode|right now)\b|\b(on|off)\s*$", re.I)


def about_the_house(text: str) -> bool:
    return bool(HOUSE_STATE.search(text) or HOUSEHOLD.search(text))


def general_knowledge(text: str) -> bool:
    """A definition or general question that merely mentions something found at home."""
    t = text.strip().lower().strip(" ?.!")
    return bool(GENERAL.search(t)) and not _HOUSE_ANCHOR.search(t) and not HOUSEHOLD.search(t)


def is_question(text: str) -> bool:
    return bool(QUESTION.search(text.strip()))


def looks_like_command(text: str, home_names: Iterable[str]) -> bool:
    """True for sentences that start like a command, are very short, or name a device or area."""
    if general_knowledge(text):
        return False
    t = " " + re.sub(r"[^a-z0-9' ]", " ", text.lower()) + " "
    if COMMAND_START.match(t.strip()):
        return True
    if len(t.split()) < MIN_WORDS and not SHORT_OK.match(t.strip()) and not short_general_question(text):
        return True
    return any(f" {n} " in t for n in home_names) or about_the_house(t)


def plan_compound(text: str, home_names: Iterable[str], max_parts: int = 4) -> list[str] | None:
    """'turn on the lamp and the porch light then play jazz' ->
    ['turn on the lamp', 'turn on the porch light', 'play jazz'], or None when it isn't a list.
    The verb is carried only onto a bare device name ("the ...", or a known device/area name)."""
    if not SPLIT.search(text):
        return None
    parts = [p.strip(" ,.") for p in SPLIT.split(text) if p and p.strip(" ,.")]
    if len(parts) < 2 or len(parts) > max_parts:
        return None
    names = [n.lower() for n in home_names]
    verb, plan = "", []
    for part in parts:
        m = VERB.match(part)
        if m:
            verb = m.group(1)
        elif verb and (re.match(r"^(the|my|our|all|both|that|those|these)\b", part, re.I)
                       or any(part.lower().startswith(n) for n in names)):
            part = f"{verb} {part}"
        plan.append(part)
    return plan


# Home Assistant 2026.11's gazetteer matcher acts on any sentence it can read as an action: "why did the
# kitchen lights turn off", "the kitchen lights turned off", "he said turn off the kitchen lights" and "don't
# turn off the kitchen lights" all turn things off. Only a request is offered to it, and recognised by its
# shape rather than by what it isn't: after fillers and "could you", it starts with a command verb, or it is
# the short form "kitchen lights off (in the kitchen) (please)".
_FILLER = re.compile(r"^((please|hey|so|um|uh|er|okay|ok|and|now|just|go ahead and|right|good ?night|good morning|"
                     r"morning)\s+)+(?=\S)", re.I)
_POLITE = re.compile(r"^(can|could|would|will) you\s+(please\s+)?", re.I)
_IMPERATIVE = re.compile(
    r"^(turn|switch|set|dim|brighten|open|close|shut|lock|unlock|start|stop|pause|resume|play|skip|power|toggle|"
    r"activate|deactivate|raise|lower|increase|decrease|change|make|put|run|cancel|mute|unmute|add|give|show|"
    r"remove|take|send|pass|move|lift|bring|cast|flatten|flat|up|down|more|less|enough|quit|reduce|boost|crank|"
    r"kill|cut|light|lights|louder|quieter|softer|brighter|dimmer|warmer|cooler|hotter|colder|bump|launch|hide|"
    r"lay|hdmi|enable|disable)\b", re.I)
# Device first, as non-native speakers and terse requests put it: "tv go hdmi three", "the light of bedroom
# more low", "bed make flat", "music more loud please".
_DEVICE_FIRST = re.compile(
    r"^(the |my )?(music|song|tv|television|bed|light|lights|lamp|lamps|thermostat|heating|heat|temperature|"
    r"volume|camera|fan|fans|blinds?|curtains?|speaker|sleep number|night mode|garage|([a-z]+ ){1,2}camera)\b", re.I)
_SHORT_FORM = re.compile(r"^[a-z0-9' ]{1,40}?\b(on|off|up|down)\b(\s+(in|on|at) (the |my )?[a-z' ]{1,30})?"
                         r"(\s+(please|now|thanks|thank you))*$", re.I)
_NEGATION = re.compile(r"\b(don'?t|do not|doesn'?t|didn'?t|never|not|no longer)\b", re.I)
_REPORTED = re.compile(
    r"\b(turned|switched|went|said|says|told|tells|asked|was|were|is|are|been|got|why|what|how|who|when|where|"
    r"which|did|does|do|should|would|could|if|i|you|he|she|they|we|it|everything|nothing|suppose|imagine|"
    r"turning|switching|opening|closing|locking|unlocking|dimming|playing|running|stopping)\b", re.I)
# "in 20 minutes turn on the porch light", "at 10 o'clock turn off the bedroom lights"
_TIME_FIRST = re.compile(r"^(in (\d+|a|an|[a-z]+( [a-z]+)?) (minutes?|mins?|hours?|seconds?)|at \d{1,2}( \d{2})?"
                         r"( o'clock| ?a ?m| ?p ?m)?|at [a-z]+( [a-z]+)?( o'clock)?|after \d+ (minutes?|mins?|hours?))"
                         r"\s+(?=\w)", re.I)


def command_shaped(text: str) -> bool:
    """A request to do something now: "switch off the kichen lights", "could you turn the fan on", "kitchen
    lights off please". Not a question, a negation, a report ("he said ..."), a statement ("the lights turned
    off") or a hypothetical ("imagine turning off the TV")."""
    t = re.sub(r"[^a-z0-9' ]", " ", text.lower())
    t = _POLITE.sub("", _FILLER.sub("", " ".join(t.split())))
    t = _FILLER.sub("", _TIME_FIRST.sub("", t))
    if not t or _NEGATION.search(t):
        return False
    if _IMPERATIVE.match(t):
        return True
    if _DEVICE_FIRST.match(t) and not _REPORTED.search(t):
        return True
    return bool(_SHORT_FORM.match(t)) and not _REPORTED.search(t)


# "look up how long to boil an egg", "search for pancake recipes", "google the population of canada":
# asked for the web on purpose, however short ("look up tylenol").
EXPLICIT_LOOKUP = re.compile(r"^(please |hey |can you |could you )*(look up|search (the web |online |the internet )?for|"
                             r"search|google|ask (brave|the web|the internet)|find out)\s+(?P<query>.+)$", re.I)


def explicit_lookup(text: str) -> str | None:
    """The question in an explicit web request, or None."""
    m = EXPLICIT_LOOKUP.match(text.strip().rstrip("?.!"))
    return m.group("query").strip() if m else None


# "turn off the lamp": the verb and the bare name, for finding which device is meant.
ON_OFF_NAME = re.compile(r"^(please )?(turn|switch|shut) (?P<onoff>on|off) (the |my )?(?P<name>[a-z0-9' ]+?)"
                         r"( please)?$|^(please )?(turn|switch|shut) (the |my )?(?P<name2>[a-z0-9' ]+?) "
                         r"(?P<onoff2>on|off)( please)?$", re.I)


def on_off_name(text: str) -> tuple[str, str] | None:
    """("off", "lamp") for "turn off the lamp" / "switch the lamp off"."""
    m = ON_OFF_NAME.match(" ".join(text.lower().strip(" .!?").split()))
    if not m:
        return None
    return (m.group("onoff") or m.group("onoff2")), (m.group("name") or m.group("name2")).strip()


# What a request is about, for "this home doesn't have that" answers: (words, what to call it). Kinds of device
# are checked against the home by the caller.
DEVICE_KINDS = [
    (re.compile(r"\b(locks?|locked|unlock|deadbolt|front door|back door|garage door|garage|gates?)\b", re.I), "lock"),
    (re.compile(r"\b(cameras?|doorbell)\b", re.I), "camera"),
    (re.compile(r"\b(tv|television|telly)\b", re.I), "tv"),
    (re.compile(r"\b(thermostat|heating|heat|air conditioning|ac)\b", re.I), "climate"),
    (re.compile(r"\b(vacuum|vacuuming|robot vacuum)\b", re.I), "vacuum"),
    (re.compile(r"\b(calendar|appointments?|schedule)\b", re.I), "calendar"),
    (re.compile(r"\bbatter(y|ies)\b", re.I), "battery"),
    (re.compile(r"\b(outside|motion|anyone at the door)\b", re.I), "outside"),
]
ROOM_WORDS = re.compile(r"\b(kitchen|living room|lounge|family room|dining room|bedroom|master bedroom|bathroom|"
                        r"office|study|hallway|hall|garage|basement|attic|laundry|nursery|kids room|guest room|"
                        r"porch|patio|garden|backyard|upstairs|downstairs|den|playroom)\b", re.I)


def device_kinds(text: str) -> list[str]:
    return [kind for pattern, kind in DEVICE_KINDS if pattern.search(text)]


def short_general_question(text: str) -> bool:
    """"Who wrote Hamlet", "what's an atom": a short wh-question about the world, not a cut-off command."""
    t = text.strip().lower().strip(" ?.!")
    return bool(re.match(r"^(who|what|what's|whats|when|where|why|how|which)\b", t)) and \
        not HOUSE_STATE.search(t) and not HOUSEHOLD.search(t)
