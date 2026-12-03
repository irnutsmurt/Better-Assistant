"""Which device a spoken name means (core/resolve.py): explicit rooms win, then exact names, then a part of a
name or a kind of device, and a whole room is never mistaken for one device."""
from core.resolve import Device, resolve

D = [Device("light.lr_lamp", frozenset({"lamp"}), "living", None),
     Device("light.mb_lamp", frozenset({"lamp"}), "master", None),
     Device("light.floor", frozenset({"floor lamp"}), "living", None),
     Device("light.k_ceiling", frozenset({"kitchen ceiling"}), "kitchen", None),
     Device("light.k_under", frozenset({"under cabinet"}), "kitchen", None),
     Device("fan.lr", frozenset({"ceiling fan"}), "living", "fan"),
     Device("fan.mb", frozenset({"bedroom fan"}), "master", "fan"),
     Device("media_player.tv", frozenset({"living room tv", "tv"}), "living", "tv"),
     Device("media_player.mb_tv", frozenset({"bedroom tv"}), "master", "tv")]
P = {"living room": ["living"], "lounge": ["living"], "master bedroom": ["master"], "bedroom": ["master"],
     "kitchen": ["kitchen"], "downstairs": ["living", "kitchen"]}


def ids(text, here):
    return [d.entity_id for d in resolve(text, D, P, here).devices]


def test_explicit_room_wins_over_the_speakers():
    assert ids("living room fan", "master") == ["fan.lr"]           # was: the bedroom fan (wrong action)
    assert ids("lamp in the bedroom", "kitchen") == ["light.mb_lamp"]  # was: every kitchen light (wrong action)
    assert ids("bedroom tv", "kitchen") == ["media_player.mb_tv"]


def test_exact_name_prefers_the_speakers_room():
    assert ids("lamp", "living") == ["light.lr_lamp"]
    assert ids("lamp", "master") == ["light.mb_lamp"]
    assert sorted(ids("lamp", "kitchen")) == ["light.lr_lamp", "light.mb_lamp"]     # ask which
    assert ids("floor lamp", "master") == ["light.floor"]                            # the one there is


def test_part_of_a_name_in_the_speakers_room():
    assert ids("ceiling light", "kitchen") == ["light.k_ceiling"]
    assert ids("fan", "master") == ["fan.mb"]


def test_rooms_and_lists_are_not_devices():
    for text in ("kitchen", "kitchen lights", "lights", "downstairs", "lamp and the fan", "the lights in the kitchen"):
        assert ids(text, "kitchen") == [], text
