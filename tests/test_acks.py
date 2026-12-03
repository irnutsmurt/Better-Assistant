from core.acks import DESCRIPTIVE, NATIVE, SHORT, Done, acknowledge, describe


def test_describe():
    kitchen = [("light.kitchen_ceiling", "Kitchen ceiling"), ("light.under_cabinet", "Under cabinet")]
    assert describe(Done("HassTurnOff", kitchen, area="kitchen")) == "Turning off the kitchen lights."
    assert describe(Done("HassTurnOff", [("media_player.tv", "TV")])) == "Turning off the TV."
    assert describe(Done("HassTurnOn", kitchen)) == "Turning on 2 lights."
    assert describe(Done("HassTurnOff", [("lock.front", "Front door")])) == "Unlocking the front door."
    assert describe(Done("HassTurnOn", [("cover.garage", "Garage door")])) == "Opening the garage door."
    assert describe(Done("HassTurnOff", kitchen + [("fan.x", "Fan")], area="kitchen")) == \
        "Turning off everything in the kitchen."
    assert describe(Done("HassNevermind", kitchen)) is None
    assert describe(Done("HassTurnOn", [("media_player.ps", "PlayStation")])) == "Turning on the PlayStation."


def test_styles():
    done = Done("HassTurnOff", [("light.a", "Lamp")])
    assert acknowledge(SHORT, done, "Turned off the light") == "Okay."
    assert acknowledge(DESCRIPTIVE, done, "Turned off the light") == "Turning off the lamp."
    assert acknowledge(NATIVE, done, "Turned off the light") == "Turned off the light"
    unlock = Done("HassTurnOff", [("lock.front", "Front door")])
    assert acknowledge(SHORT, unlock, "Unlocked", sensitive=True) == "Unlocking the front door."
