

def test_house_state_questions_never_go_to_the_web():
    from core.guards import looks_like_command
    for q in ("what lights are on the house right now", "is the garage door open",
              "what's playing on the tv", "are the doors locked"):
        assert looks_like_command(q, []), q
    for q in ("how far away is the moon", "why do cats purr", "who won the world series in 1998"):
        assert not looks_like_command(q, []), q


def test_command_shaped():
    from core.guards import command_shaped
    for text in ("switch off the kichen lights", "could you turn the fan on please", "um please turn on the hallway light",
                 "go ahead and turn off the kitchen lights", "kitchen lights off", "can you shut off the lights",
                 "kitchen lights off please", "lights off in the kitchen", "turn the lights off in the kitchen.",
                 "would you please dim the living room lamp", "set the fan to fifty percent"):
        assert command_shaped(text), text
    for text in ("why did the kitchen lights turn off", "did you turn off the tv", "don't turn off the kitchen lights",
                 "should i turn off the kitchen lights", "what happens if i turn off the lights",
                 "remind me to turn off the tv", "i turned off the tv", "do not unlock the door",
                 "is the kitchen light on", "imagine turning off the tv", "hypothetically turn off the kitchen lights",
                 "he said turn off the kitchen lights", "say turn off the kitchen lights",
                 "my note says turn off the tv", "the kitchen lights turned off", "the kitchen lights are off",
                 "suppose i asked you to unlock the front door", "any idea why the kitchen lights turned off",
                 "in case of fire unlock the front door", "repeat after me unlock the front door",
                 "she told me to turn off the tv", "i wonder if the kitchen lights are off",
                 "the song is called turn off the lights", "everything is off", "the tv was on"):
        assert not command_shaped(text), text


def test_command_shaped_rarely_rejects_real_requests():
    """The request check only gates Home Assistant's near-miss matcher, lists and the tidied retry (our own
    sentences aren't gated), but it mustn't turn away ordinary requests: at most 10% of the device-command
    phrasings in the dataset, which includes non-native and speech-to-text styles."""
    import json
    from pathlib import Path

    from core.guards import command_shaped
    device = {"RoomOff", "RoomOn", "LightDim", "LightBrighten", "LightWarmer", "LightCooler", "TvApp", "TvSource",
              "BedRaise", "BedFlatten", "BedPreset", "BedNumber", "MusicLouder", "MusicQuieter", "MusicStop",
              "MusicPlay", "ClimateWarmer", "ClimateCooler", "ClimateMode", "DoorClose", "NightOn", "NightOff",
              "CameraShow", "CameraClose", "DelayedCommand", "TimedCommand", "MusicMove"}
    rows = [json.loads(line) for name in ("phrasings.jsonl", "phrasings_broken.jsonl")
            for line in (Path(__file__).parent / "data" / name).open()]
    texts = [r["text"] for r in rows if r["intent"] in device]
    rejected = [t for t in texts if not command_shaped(t)]
    assert len(rejected) <= 0.10 * len(texts), rejected


def test_household_questions_never_reach_the_web():
    """Questions about this house, its people or this assistant are never searched (bench: 51 did)."""
    from core.guards import looks_like_command
    for text in ("um is guest mode still on", "the night mode is on?", "which is my sleep number", "what do i have on monday",
                 "what've i got coming up next", "what are you able to do", "which person is talk to you",
                 "can you tell me what i asked you to remember", "is everything alright with the house",
                 "which music is playing now", "um who's at the door", "how many minute the alarm wait when I snooze?",
                 "which lights are lighted?", "how hot is inside now", "did i put the scissors",
                 "could you put a meeting with sam on friday at 10", "is too hot make more cold",
                 "when I arrive home remember me for take out the trash", "when Sam arrive tell him I am in the shop",
                 "is too dark here, up the light"):
        assert looks_like_command(text, []), text


def test_general_knowledge_isnt_a_failed_command():
    """A room or device name inside a definition question doesn't make it a command."""
    from core.guards import general_knowledge, is_question, looks_like_command
    names = ["kitchen", "garage", "garage door", "queen"]
    for text in ("who is queen", "define gravity", "what is a kitchen island", "how does a garage door opener work",
                 "what's the difference between a cat and a dog", "what is an air fryer"):
        assert general_knowledge(text) and is_question(text) and not looks_like_command(text, names), text
    for text in ("what is the kitchen temperature", "is the garage door open", "what is my sleep number",
                 "who is at the front door"):
        assert not general_knowledge(text), text
