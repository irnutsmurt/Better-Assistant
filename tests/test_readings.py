"""Room readings by voice: "what's the CO2", "how's the air in the bedroom", "humidity in the garage",
with speech-to-text's spellings of CO2."""
import pytest

from core.devices import reading_kind, say_reading
from core.intents import recognize, recognize_loosely

LISTS = {"reading_area": ["living room", "garage", "bedroom"], "area": ["living room", "kitchen"]}


@pytest.mark.parametrize("text,reading,area", [
    ("what's the CO2", "co2", None),
    ("What is the CO2 level?", "co2", None),
    ("check the co2", "co2", None),
    ("CO2 level", "co2", None),
    ("co2", "co2", None),
    ("how's the CO2 looking", "co2", None),
    ("what's the CO2 in the living room", "co2", "living room"),
    ("what's the living room CO2", "co2", "living room"),
    ("how much CO2 is in here", "co2", None),
    ("is the CO2 too high", "co2", None),
    ("what is the carbon dioxide level", "co2", None),
    ("What's the C02?", "co2", None),
    ("what's the C.O.2 level", "co2", None),
    ("what's the CO₂", "co2", None),
    ("what's the co two level", "co2", None),
    ("hey what's the CO2 level right now please", "co2", None),
    ("what's the humidity in the garage", "humidity", "garage"),
    ("how humid... humidity in the bedroom", None, None),
    ("how's the air quality", "air", None),
    ("how is the air in the bedroom", "air", "bedroom"),
    ("is the air ok", "air", None),
    ("what's the VOC level", "voc", None),
    ("what's the PM 2.5", "pm25", None),
])
def test_reading_questions(text, reading, area):
    r = recognize(text, lists=LISTS)
    if reading is None:
        return                                            # just mustn't crash
    assert r and r.intent == "ReadingQuery", text
    assert r.slots.get("reading") == reading and r.slots.get("area") == area


@pytest.mark.parametrize("text", ["what's the air conditioning set to", "turn on the air purifier"])
def test_not_readings(text):
    r = recognize(text, lists=LISTS)
    assert not r or r.intent != "ReadingQuery"


def test_keywords_catch_broken_grammar():
    r = recognize_loosely("co2 living room how much", lists=LISTS)
    assert r and r.intent == "ReadingQuery" and r.slots["reading"] == "co2"


def test_which_sensors_count():
    assert reading_kind("carbon_dioxide", "AG Pro CO2") == "co2"
    assert reading_kind(None, "AG Pro VOC Index") == "voc"
    assert reading_kind("humidity", "Garage temperature sensor Humidity (raw, ÷10)") is None
    assert reading_kind("temperature", "Garage temperature") == "temperature"     # room temperature (M2)
    assert reading_kind(None, "Kitchen light") is None


def test_what_it_says():
    assert say_reading("co2", [("Living Room", {"co2": 751.0})]) == \
        "The CO2 in the living room is 751 parts per million, which is good."
    assert "let some fresh air in" in say_reading("co2", [("Bedroom", {"co2": 1200})])
    assert say_reading("humidity", [("Garage", {"humidity": 66.2}), ("Bedroom", {"humidity": 73.6})]) == \
        "The humidity is 66 percent in the garage and 74 in the bedroom."
    assert say_reading("air", [("Living Room", {"co2": 751, "pm25": 0.97, "voc": 429})]) == \
        "In the living room, the CO2 is 751, good; fine dust is 1, good; the VOC level is 429, high, so let some fresh air in."
    assert say_reading("co2", [("Garage", {"humidity": 60})]) == "I don't have a sensor for the CO2."
