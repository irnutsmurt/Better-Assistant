"""Fictional households for end-to-end tests and benchmarks. Nothing here is a real home.

Each household is built inside a bare Home Assistant running the real conversation, intent and Assist pipeline
integrations, with real floor, area, device and entity registries (aliases, device classes, platforms,
exposure, unavailable and hidden entities), so Better Assistant's own device discovery (`async_detect`) runs on
it exactly as on a real install. Device services are recorded rather than performed: the benchmark scores which
service was called on which entity, and answers are scored on their words.

  rivera()     a well-equipped two-floor house: three voice speakers, Music Assistant, TVs, locks, a garage door,
               an alarm panel, cameras, thermostats, room sensors, air quality, calendars, lists, three people
               with phones, batteries, a vacuum, duplicate names ("Lamp" twice), aliases, unexposed and
               unavailable entities, network gear that must never be switched with a room
  apartment()  one floor, two rooms, a few lights, one speaker; no locks, cameras, music system or calendars
  studio()     one room, two lights, one speaker, nothing else
"""
from __future__ import annotations

from dataclasses import dataclass, field
import types
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from homeassistant import bootstrap, config_entries, loader
from homeassistant.components import conversation
from homeassistant.components.conversation.const import DATA_COMPONENT
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.setup import async_setup_component

from custom_components.better_assistant import BetterAssistantRuntimeData
from custom_components.better_assistant.conversation import BetterAssistantAgent
from custom_components.better_assistant.discovery import async_detect
from custom_components.better_assistant.skills import Skills
from custom_components.better_assistant.store import BetterAssistantStore

AGENT = "conversation.better_assistant"


@dataclass
class E:
    """An entity: object id, name, state, attributes. exposed=None keeps Home Assistant's default."""
    domain: str
    obj: str
    name: str
    state: str = "off"
    attrs: dict[str, Any] = field(default_factory=dict)
    exposed: bool | None = None
    aliases: tuple[str, ...] = ()
    category: str | None = None
    translation_key: str | None = None

    @property
    def entity_id(self) -> str:
        return f"{self.domain}.{self.obj}"


@dataclass
class D:
    """A device in an area, from an integration (platform), with its entities."""
    key: str
    name: str
    area: str | None
    platform: str
    entities: list[E]
    model: str = ""
    manufacturer: str = ""
    user: str | None = None           # mobile_app phones: the Home Assistant user they belong to


@dataclass
class Household:
    name: str
    floors: list[tuple[str, str, tuple[str, ...]]]                     # id, name, aliases
    areas: list[tuple[str, str, str | None, tuple[str, ...]]]           # id, name, floor, aliases
    devices: list[D]
    people: list[tuple[str, str, str | None, tuple[str, ...]]]          # slug, name, user id, device trackers
    satellites: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------- households
def _light(obj, name, state="off", **kw):
    return E("light", obj, name, state, {"supported_color_modes": ["brightness"], "color_mode": "brightness",
                                         "brightness": 180 if state == "on" else None}, **kw)


def _sensor(obj, name, value, device_class, unit, **kw):
    return E("sensor", obj, name, str(value), {"device_class": device_class, "unit_of_measurement": unit,
                                               "state_class": "measurement"}, **kw)


def _battery(obj, name, value):
    return E("sensor", obj, name, str(value), {"device_class": "battery", "unit_of_measurement": "%"},
             category="diagnostic")


def _satellite(key, name, area):
    return D(key, name, area, "esphome", [
        E("assist_satellite", f"{key}_assist_satellite", f"{name} Assist satellite", "idle", {"supported_features": 3},
          exposed=False),
        E("media_player", f"{key}_media_player", f"{name} Media player", "idle", {"supported_features": 0x2000 | 4},
          exposed=False),
        E("light", f"{key}_led_ring", f"{name} LED ring", "off", category="config", exposed=False),
    ], model="Home Assistant Voice PE", manufacturer="Nabu Casa")


def _phone(key, name, user, model, battery):
    return D(key, name, None, "mobile_app", [
        E("device_tracker", f"{key}", name, "home", {"source_type": "gps"}),
        _battery(f"{key}_battery_level", f"{name} Battery level", battery),
    ], model=model, manufacturer="Example", user=user)


def rivera() -> Household:
    """The Riveras: Alex and Sam, and their daughter Maya."""
    return Household(
        name="Rivera",
        floors=[("downstairs", "Downstairs", ("ground floor", "first floor")),
                ("upstairs", "Upstairs", ("second floor",))],
        areas=[
            ("kitchen", "Kitchen", "downstairs", ()),
            ("living_room", "Living Room", "downstairs", ("lounge", "family room")),
            ("dining_room", "Dining Room", "downstairs", ()),
            ("hallway", "Hallway", "downstairs", ("entry", "front hall")),
            ("office", "Office", "downstairs", ("study",)),
            ("half_bath", "Half Bath", "downstairs", ("downstairs bathroom", "powder room")),
            ("garage", "Garage", "downstairs", ()),
            ("master_bedroom", "Master Bedroom", "upstairs", ("main bedroom", "our bedroom")),
            ("maya_room", "Maya's Room", "upstairs", ("kids room",)),
            ("guest_room", "Guest Room", "upstairs", ()),
            ("upstairs_bath", "Upstairs Bathroom", "upstairs", ("main bathroom",)),
            ("landing", "Landing", "upstairs", ("upstairs hall",)),
            ("front_porch", "Front Porch", None, ("porch",)),
            ("backyard", "Backyard", None, ("back yard", "garden")),
        ],
        devices=[
            # lights (one name used twice: "Lamp")
            D("hue_kitchen", "Kitchen lights", "kitchen", "hue", [
                _light("kitchen_ceiling", "Kitchen ceiling", "on"), _light("kitchen_under_cabinet", "Under cabinet")],
              model="Hue bridge"),
            D("hue_dining", "Dining chandelier", "dining_room", "hue", [_light("dining_chandelier", "Chandelier")]),
            D("hue_living", "Living room lamps", "living_room", "hue", [
                _light("living_room_lamp", "Lamp", "on"), _light("living_room_floor_lamp", "Floor lamp")]),
            D("hue_master", "Master bedroom lamps", "master_bedroom", "hue", [
                _light("master_bedroom_lamp", "Lamp"), _light("master_bedroom_ceiling", "Bedroom ceiling")]),
            D("hue_office", "Office lights", "office", "hue", [_light("office_reading_lamp", "Reading lamp")]),
            D("hue_hall", "Hallway light", "hallway", "hue", [_light("hallway", "Hallway light", aliases=("entry light",))]),
            D("hue_maya", "Maya's ceiling", "maya_room", "hue", [_light("maya_ceiling", "Maya's ceiling light")]),
            D("hue_guest", "Guest room light", "guest_room", "hue", [_light("guest_room", "Guest room light", exposed=False)]),
            D("hue_bath", "Bathroom light", "upstairs_bath", "hue", [
                E("light", "upstairs_bath", "Bathroom light", "unavailable")]),
            D("hue_porch", "Porch light", "front_porch", "hue", [_light("porch", "Porch light")]),
            D("zw_string", "String lights", "backyard", "zwave_js", [E("switch", "string_lights", "String lights")]),
            # plugs: two to switch with the room, network gear never
            D("kasa_coffee", "Coffee maker plug", "kitchen", "tplink", [
                E("switch", "coffee_maker", "Coffee maker", "on", {"device_class": "outlet"})]),
            D("kasa_tree", "Tree plug", "living_room", "tplink", [
                E("switch", "christmas_tree", "Christmas tree", "on", {"device_class": "outlet"}, aliases=("tree",))]),
            D("kasa_heater", "Heater plug", "master_bedroom", "tplink", [
                E("switch", "space_heater", "Space heater", "off", {"device_class": "outlet"}, aliases=("heater",))]),
            D("kasa_rack", "Network rack plug", "office", "tplink", [
                E("switch", "network_rack", "Network rack", "on", {"device_class": "outlet"})]),
            D("kasa_nas", "NAS plug", "office", "tplink", [E("switch", "nas", "NAS", "on", {"device_class": "outlet"})]),
            # fans
            D("fan_living", "Living room fan", "living_room", "bond", [
                E("fan", "living_room_ceiling_fan", "Ceiling fan", "off", {"percentage": 0, "supported_features": 1})]),
            D("fan_master", "Bedroom fan", "master_bedroom", "bond", [
                E("fan", "master_bedroom_fan", "Bedroom fan", "on", {"percentage": 50, "supported_features": 1})]),
            # climate and room sensors
            D("ecobee_down", "Downstairs thermostat", "hallway", "ecobee", [
                E("climate", "downstairs", "Downstairs thermostat", "heat",
                  {"current_temperature": 67, "temperature": 68, "hvac_modes": ["off", "heat", "cool", "auto"],
                   "preset_modes": ["home", "away", "sleep"], "preset_mode": "home", "supported_features": 401,
                   "unit_of_measurement": "°F"})]),
            D("ecobee_up", "Upstairs thermostat", "landing", "ecobee", [
                E("climate", "upstairs", "Upstairs thermostat", "heat",
                  {"current_temperature": 66, "temperature": 67, "hvac_modes": ["off", "heat", "cool", "auto"],
                   "preset_modes": ["home", "away", "sleep"], "preset_mode": "home", "supported_features": 401,
                   "unit_of_measurement": "°F"})]),
            D("zha_kitchen_temp", "Kitchen sensor", "kitchen", "zha", [
                _sensor("kitchen_temperature", "Kitchen temperature", 70.1, "temperature", "°F"),
                _sensor("kitchen_humidity", "Kitchen humidity", 41, "humidity", "%"),
                _battery("kitchen_sensor_battery", "Kitchen sensor battery", 12)]),
            D("zha_master_temp", "Bedroom sensor", "master_bedroom", "zha", [
                _sensor("master_bedroom_temperature", "Bedroom temperature", 64.4, "temperature", "°F"),
                _sensor("master_bedroom_humidity", "Bedroom humidity", 55, "humidity", "%"),
                _battery("master_bedroom_sensor_battery", "Bedroom sensor battery", 81)]),
            D("zha_maya_temp", "Maya's sensor", "maya_room", "zha", [
                _sensor("maya_room_temperature", "Maya's room temperature", 69.0, "temperature", "°F")]),
            D("zha_garage_temp", "Garage sensor", "garage", "zha", [
                _sensor("garage_temperature", "Garage temperature", 48.2, "temperature", "°F")]),
            D("zha_bath", "Bathroom sensor", "upstairs_bath", "zha", [
                _sensor("upstairs_bath_humidity", "Bathroom humidity", 78, "humidity", "%")]),
            D("ag_living", "Air monitor", "living_room", "airgradient", [
                _sensor("air_monitor_co2", "Air monitor carbon dioxide", 980, "carbon_dioxide", "ppm"),
                _sensor("air_monitor_pm25", "Air monitor PM2.5", 8, "pm25", "µg/m³"),
                _sensor("air_monitor_temperature", "Air monitor temperature", 71.3, "temperature", "°F"),
                _sensor("air_monitor_humidity", "Air monitor humidity", 44, "humidity", "%")]),
            D("ag_outdoor", "Outdoor air", "backyard", "airgradient", [
                _sensor("outdoor_pm25", "Outdoor PM2.5", 21, "pm25", "µg/m³"),
                _sensor("outdoor_temperature", "Outdoor temperature", 52.0, "temperature", "°F")]),
            # security
            D("august_front", "Front door lock", "hallway", "august", [
                E("lock", "front_door", "Front door", "locked"), _battery("front_door_battery", "Front door battery", 34)]),
            D("august_back", "Back door lock", "kitchen", "august", [E("lock", "back_door", "Back door", "locked")]),
            D("myq_garage", "Garage door opener", "garage", "myq", [
                E("cover", "garage_door", "Garage door", "closed", {"device_class": "garage", "supported_features": 3})]),
            D("blinds_living", "Living room blinds", "living_room", "somfy", [
                E("cover", "living_room_blinds", "Living room blinds", "open",
                  {"device_class": "blind", "supported_features": 15, "current_position": 100})]),
            D("alarm_panel", "Alarm panel", "hallway", "manual", [
                E("alarm_control_panel", "home_alarm", "Home alarm", "disarmed", {"supported_features": 63})]),
            D("frigate_front", "Front door camera", "front_porch", "frigate", [
                E("camera", "front_door", "Front door camera", "idle", aliases=("doorbell",)),
                E("binary_sensor", "front_door_person_occupancy", "Front door person occupancy", "off",
                  {"device_class": "occupancy"})]),
            D("frigate_drive", "Driveway camera", "front_porch", "frigate", [
                E("camera", "driveway", "Driveway camera", "idle"),
                E("binary_sensor", "driveway_person_occupancy", "Driveway person occupancy", "off",
                  {"device_class": "occupancy"})]),
            D("frigate_back", "Backyard camera", "backyard", "frigate", [
                E("camera", "backyard", "Backyard camera", "idle"),
                E("binary_sensor", "backyard_motion", "Backyard motion", "on", {"device_class": "motion"}),
                _battery("backyard_motion_battery", "Backyard motion battery", 9)]),
            # TVs and music
            D("tv_living", "Living room TV", "living_room", "androidtv_remote", [
                E("media_player", "living_room_tv", "Living room TV", "on",
                  {"device_class": "tv", "supported_features": 0x5BBF, "source_list": ["HDMI 1", "HDMI 2", "PlayStation"],
                   "source": "HDMI 1"}, aliases=("tv", "television")),
                E("remote", "living_room_tv", "Living room TV remote", "on", exposed=False)], model="Google TV"),
            D("cast_master_tv", "Bedroom TV", "master_bedroom", "cast", [
                E("media_player", "master_bedroom_tv", "Bedroom TV", "off", {"device_class": "tv", "supported_features": 0x5BBF})],
              model="Chromecast with Google TV"),
            D("ma_kitchen", "Kitchen speaker", "kitchen", "music_assistant", [
                E("media_player", "kitchen_speaker", "Kitchen speaker", "idle", {"supported_features": 0x7FFFF})]),
            D("ma_living", "Living room speaker", "living_room", "music_assistant", [
                E("media_player", "living_room_speaker", "Living room speaker", "playing",
                  {"supported_features": 0x7FFFF, "media_title": "Clair de Lune", "media_artist": "Debussy",
                   "volume_level": 0.4})]),
            D("ma_master", "Bedroom speaker", "master_bedroom", "music_assistant", [
                E("media_player", "master_bedroom_speaker", "Bedroom speaker", "idle", {"supported_features": 0x7FFFF})]),
            D("cast_group", "Downstairs speakers", None, "cast", [
                E("media_player", "downstairs_speakers", "Downstairs speakers", "off", {"supported_features": 0x5BBF})],
              model="Google Cast Group"),
            # calendars, lists, weather, vacuum
            D("cal", "Calendars", None, "caldav", [
                E("calendar", "family", "Family", "off", {"supported_features": 7}),
                E("calendar", "alex_work", "Alex work", "off", {"supported_features": 0}),
                E("calendar", "holidays", "Holidays", "off", {"supported_features": 0})]),
            D("lists", "Lists", None, "local_todo", [
                E("todo", "chores", "Chores", "1", {"supported_features": 15})]),
            D("met", "Home weather", None, "met", [
                E("weather", "home", "Home", "rainy", {"temperature": 52, "humidity": 80, "temperature_unit": "°F",
                                                      "supported_features": 3})]),
            D("roborock", "Robot vacuum", "living_room", "roborock", [
                E("vacuum", "robo", "Robo", "docked", {"supported_features": 0x3FFF}),
                _battery("robo_battery", "Robo battery", 100)]),
            # phones
            _phone("alex_phone", "Alex's phone", "u-alex", "Pixel 9", 67),
            _phone("sam_phone", "Sam's phone", "u-sam", "iPhone 16", 18),
            # voice speakers
            _satellite("kitchen_voice", "Kitchen voice", "kitchen"),
            _satellite("living_room_voice", "Living room voice", "living_room"),
            _satellite("bedroom_voice", "Bedroom voice", "master_bedroom"),
        ],
        people=[("alex", "Alex", "u-alex", ("device_tracker.alex_phone",)),
                ("sam", "Sam", "u-sam", ("device_tracker.sam_phone",)),
                ("maya", "Maya", None, ())],
        satellites=["assist_satellite.kitchen_voice_assist_satellite",
                    "assist_satellite.living_room_voice_assist_satellite",
                    "assist_satellite.bedroom_voice_assist_satellite"],
    )


def apartment() -> Household:
    """A one-bedroom flat: lights in two rooms, one plug, one speaker, nothing else."""
    return Household(
        name="Apartment",
        floors=[],
        areas=[("living_room", "Living Room", None, ()), ("bedroom", "Bedroom", None, ())],
        devices=[
            D("wiz_living", "Living room lights", "living_room", "wiz", [
                _light("living_room_ceiling", "Living room ceiling", "on"), _light("living_room_lamp", "Lamp")]),
            D("wiz_bed", "Bedroom light", "bedroom", "wiz", [_light("bedroom", "Bedroom light")]),
            D("plug_kettle", "Kettle plug", "living_room", "tplink", [
                E("switch", "kettle", "Kettle", "off", {"device_class": "outlet"})]),
            _satellite("flat_voice", "Voice speaker", "living_room"),
        ],
        people=[("jordan", "Jordan", "u-jordan", ())],
        satellites=["assist_satellite.flat_voice_assist_satellite"],
    )


def studio() -> Household:
    """One room, two lights and a speaker."""
    return Household(
        name="Studio",
        floors=[],
        areas=[("studio", "Studio", None, ())],
        devices=[
            D("bulbs", "Bulbs", "studio", "tuya", [_light("desk", "Desk light"), _light("bed", "Bed light")]),
            _satellite("studio_voice", "Voice speaker", "studio"),
        ],
        people=[("riley", "Riley", "u-riley", ())],
        satellites=["assist_satellite.studio_voice_assist_satellite"],
    )


# ---------------------------------------------------------------------------------------------- building
RECORDED = {
    "light": ("turn_on", "turn_off", "toggle"), "switch": ("turn_on", "turn_off", "toggle"),
    "fan": ("turn_on", "turn_off", "set_percentage", "increase_speed", "decrease_speed"),
    "climate": ("set_temperature", "set_hvac_mode", "set_preset_mode", "turn_on", "turn_off"),
    "cover": ("open_cover", "close_cover", "set_cover_position", "stop_cover"),
    "lock": ("lock", "unlock", "open"),
    "alarm_control_panel": ("alarm_arm_home", "alarm_arm_away", "alarm_disarm"),
    "media_player": ("turn_on", "turn_off", "media_play", "media_pause", "media_stop", "media_next_track",
                     "media_previous_track", "volume_set", "volume_up", "volume_down", "volume_mute",
                     "select_source", "play_media", "join", "unjoin"),
    "remote": ("turn_on", "turn_off", "send_command"),
    "vacuum": ("start", "pause", "stop", "return_to_base"),
    "homeassistant": ("turn_on", "turn_off", "toggle"),
    "camera": ("play_stream",),
    "music_assistant": ("play_media", "transfer_queue"),
    "assist_satellite": ("announce",),
    "tts": ("speak",),
    "todo": ("add_item", "update_item", "remove_item"),
    "calendar": ("create_event",),
}


async def build_household(tmp_path, household: Household, options: dict[str, Any] | None = None):
    """The household inside a bare Home Assistant, with Better Assistant set up on it the way a real install
    detects devices. Same shape as house_ha.build: hass, calls, entry, skills, agent."""
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    hass.http = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    hass.config.components.add("http")
    for domain in ("homeassistant", "conversation", "intent", "assist_pipeline"):
        assert await async_setup_component(hass, domain, {}), domain
    # The device integrations themselves, with no devices: they register Home Assistant's own voice intents
    # (pause, volume, vacuum, thermostat, weather, …), which then call the recorded services below.
    for domain in ("light", "switch", "fan", "cover", "lock", "climate", "media_player", "vacuum", "weather"):
        await async_setup_component(hass, domain, {})
    # Home Assistant's own Shopping list, really set up (it keeps its items in this test's config folder)
    shopping = config_entries.ConfigEntry(
        version=1, minor_version=1, domain="shopping_list", title="Shopping list", data={}, source="user",
        options={}, unique_id="shopping_list", discovery_keys={}, subentries_data=None)
    await hass.config_entries.async_add(shopping)
    await hass.async_block_till_done()

    floors, areas, devs, ents = fr.async_get(hass), ar.async_get(hass), dr.async_get(hass), er.async_get(hass)
    floor_ids = {fid: floors.async_create(name, aliases=set(al)).floor_id for fid, name, al in household.floors}
    area_ids = {aid: areas.async_create(name, floor_id=floor_ids.get(floor) if floor else None, aliases=set(al)).id
                for aid, name, floor, al in household.areas}

    entries: dict[str, config_entries.ConfigEntry] = {}

    def entry_for(platform: str, data: dict | None = None, key: str = "") -> config_entries.ConfigEntry:
        """A config entry per integration (per phone for mobile_app), registered without setting anything up:
        the devices only need somewhere to belong."""
        k = f"{platform}:{key}"
        if k not in entries:
            entry = config_entries.ConfigEntry(
                version=1, minor_version=1, domain=platform, title=platform, data=data or {}, source="user",
                options={}, unique_id=k, discovery_keys={}, subentries_data=None)
            hass.config_entries._entries[entry.entry_id] = entry  # noqa: SLF001 - fixture only, nothing to set up
            entries[k] = entry
        return entries[k]

    calls: list[tuple[str, str, Any]] = []

    async def record(call):
        calls.append((call.domain, str(call.service), call.data.get("entity_id")))

    for domain, services in RECORDED.items():
        for svc in services:                     # replaces the integrations' own entity services: recorded
            hass.services.async_register(domain, svc, record)

    async def get_events(call) -> ServiceResponse:
        calls.append(("calendar", "get_events", call.data.get("entity_id")))
        return {eid: {"events": [{"summary": "Dentist", "start": "2026-12-04T15:00:00", "end": "2026-12-04T16:00:00"}]
                      if eid == "calendar.family" else []}
                for eid in ([call.data["entity_id"]] if isinstance(call.data["entity_id"], str) else call.data["entity_id"])}
    hass.services.async_register("calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY)

    async def get_forecasts(call) -> ServiceResponse:
        return {"weather.home": {"forecast": [
            {"datetime": "2026-12-04T12:00:00", "condition": "rainy", "temperature": 54, "templow": 44,
             "precipitation_probability": 80}]}}
    hass.services.async_register("weather", "get_forecasts", get_forecasts, supports_response=SupportsResponse.ONLY)

    for dev in household.devices:
        entry = entry_for(dev.platform, {"user_id": dev.user} if dev.user else None, dev.key if dev.user else "")
        device = devs.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(dev.platform, dev.key)},
                                          name=dev.name, model=dev.model or None, manufacturer=dev.manufacturer or None)
        if dev.area:
            devs.async_update_device(device.id, area_id=area_ids[dev.area])
        for e in dev.entities:
            reg = ents.async_get_or_create(e.domain, dev.platform, f"{dev.key}_{e.obj}", suggested_object_id=e.obj,
                                           config_entry=entry, device_id=device.id, original_name=e.name,
                                           original_device_class=e.attrs.get("device_class"),
                                           translation_key=e.translation_key,
                                           entity_category=er.EntityCategory(e.category) if e.category else None)
            assert reg.entity_id == e.entity_id, (reg.entity_id, e.entity_id)
            if e.aliases:
                ents.async_update_entity(e.entity_id, aliases={*e.aliases, er.COMPUTED_NAME})
            hass.states.async_set(e.entity_id, e.state, {"friendly_name": e.name, **e.attrs})
            if e.exposed is not None:
                async_expose_entity(hass, conversation.DOMAIN, e.entity_id, e.exposed)
            if dev.platform == "mobile_app" and e.domain == "device_tracker":   # named like the real one
                from homeassistant.util import slugify  # noqa: PLC0415
                hass.services.async_register("notify", f"mobile_app_{slugify(dev.name)}", record)
    for slug, name, user, trackers in household.people:
        hass.states.async_set(f"person.{slug}", "home", {"friendly_name": name, "user_id": user,
                                                         "device_trackers": list(trackers)})
    hass.states.async_set("zone.home", "zoning", {"friendly_name": "Home", "latitude": 0, "longitude": 0, "radius": 100})

    entry = config_entries.ConfigEntry(                     # real, so settings changes save; not set up itself
        version=1, minor_version=1, domain="better_assistant", title="Better Assistant", data={}, source="user",
        options=dict(options or {}), unique_id="better_assistant", discovery_keys={}, subentries_data=None)
    hass.config_entries._entries[entry.entry_id] = entry  # noqa: SLF001 - fixture only
    store = BetterAssistantStore(hass, entry.entry_id)
    await store.async_load()
    store.data["detected"] = async_detect(hass, entry.options)          # Better Assistant's own discovery
    entry.runtime_data = BetterAssistantRuntimeData(store=store)
    skills = Skills(hass, entry)
    await skills.async_start()
    entry.runtime_data.skills = skills
    agent = BetterAssistantAgent(entry)
    agent.entity_id = AGENT
    await hass.data[DATA_COMPONENT].async_add_entities([agent])
    await hass.async_block_till_done()
    return types.SimpleNamespace(hass=hass, calls=calls, entry=entry, skills=skills, agent=agent, area_ids=area_ids,
                                 household=household, satellites=household.satellites)


async def stop(h) -> None:
    h.skills.async_stop()
    await h.hass.async_stop(force=True)
