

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
