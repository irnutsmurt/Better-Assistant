"""Speech-to-text noise before a command, heard on a Voice PE ("The announce dinner is ready.")."""
import pytest
from core.normalize import tidy


@pytest.mark.parametrize("heard, meant", [
    ("the announce dinner is ready", "announce dinner is ready"),
    ("the announced dinner is ready", "announce dinner is ready"),
    ("and turn off the kitchen lights", "turn off the kitchen lights"),
    ("a set an alarm for 7", "set an alarm for 7"),
])
def test_noise_before_a_command(heard, meant):
    assert tidy(heard) == meant


@pytest.mark.parametrize("text", ["the tv is on", "the lights are on", "a timer is ringing", "and then what"])
def test_ordinary_sentences_are_left(text):
    assert tidy(text) == text
