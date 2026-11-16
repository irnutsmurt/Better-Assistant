"""Voice match inside a bare Home Assistant core: voiceprints rebuilt from clips on disk, who-is-speaking
read by the skills, and the Recordings tab (list, play permissions, "That was...", delete).
The model isn't downloaded here: a fake embedder stands in. Skipped when Home Assistant isn't installed."""
import asyncio
import json
import time
import types

import numpy as np
import pytest

pytest.importorskip("homeassistant")

from homeassistant import bootstrap, config_entries, loader  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.better_assistant import voice_match as vmf, voice_panel  # noqa: E402
from custom_components.better_assistant.core import voicematch as vm  # noqa: E402
from custom_components.better_assistant.core.voicetrain import wav_bytes  # noqa: E402

rng = np.random.default_rng(3)
D = 192
JORDAN, RILEY = vm.unit(rng.normal(size=D)), vm.unit(rng.normal(size=D))


@pytest.fixture
async def hass(tmp_path):
    h = HomeAssistant(str(tmp_path))
    loader.async_setup(h)
    h.config_entries = config_entries.ConfigEntries(h, {})
    await bootstrap.async_load_base_functionality(h)
    h.states.async_set("person.jordan", "home", {"friendly_name": "Jordan", "user_id": "u-jordan"})
    h.states.async_set("person.riley", "home", {"friendly_name": "Riley", "user_id": "u-riley"})
    yield h
    await h.async_stop(force=True)


def put(root, label, person, name, center, meta=None):
    """A clip with a cached embedding near `center` (so no model is needed)."""
    folder = root / label / person.split(".")[-1]
    folder.mkdir(parents=True, exist_ok=True)
    wav = folder / f"{name}.wav"
    wav.write_bytes(wav_bytes(b"\0\0" * 16000, 16000))
    wav.with_suffix(".json").write_text(json.dumps({"person": person, "label": label, "transcript": name, **(meta or {})}))
    np.save(wav.with_name(wav.stem + ".emb.npy"), vm.unit(center + rng.normal(0, 0.04, D)))
    return wav


def matcher(hass):
    entry = types.SimpleNamespace(entry_id="e", options={}, runtime_data=None)
    m = vmf.VoiceMatcher(hass, entry)
    m.status = "ready"
    m._strangers = np.array([vm.unit(rng.normal(size=D)) for _ in range(80)], np.float32)
    m._embedder = lambda samples: JORDAN              # every live request sounds like Jordan
    entry.runtime_data = types.SimpleNamespace(matcher=m, trainer=None, skills=None)
    return m


async def test_rebuild_drops_odd_clips_and_identifies(hass):
    root = vmf.voice_dir(hass)
    for i in range(8):
        put(root, "train", "person.jordan", f"20261113T1000{i:02d}Z_{i}", JORDAN)
    put(root, "train", "person.jordan", "20261113T100099Z_9", RILEY)            # the TV in Jordan's training
    for i in range(6):
        put(root, "train", "person.riley", f"20261113T1100{i:02d}Z_{i}", RILEY)
    put(root, "test", "unknown", "20261113T120000Z_1", JORDAN)                  # everyday, unconfirmed: not used
    m = matcher(hass)
    await m.async_rebuild()
    by = {p["person"]: p for p in m.prints}
    assert by["person.jordan"]["grade"] == "ready" and len(by["person.jordan"]["clips"]) == 8
    assert by["person.jordan"]["dropped"] == ["train~jordan~20261113T100099Z_9"]
    assert len(by["person.riley"]["clips"]) == 6
    assert json.loads((root / "prints.json").read_text())[0]["person"] in ("person.riley", "person.jordan")
    match = await m.async_identify(b"\1\0" * 16000, 16000)
    assert match.person == "person.jordan" and m.recent() is match
    m._last = (match, time.time() - 60)
    assert m.recent() is None                                                # only for the request it came with


async def test_recordings_tab_permissions_assign_and_delete(hass, monkeypatch):
    root = vmf.voice_dir(hass)
    jordan_clip = put(root, "test", "person.jordan", "20261113T130000Z_1", JORDAN, {"match": {"person": "person.jordan", "score": 0.6}})
    unknown = put(root, "test", "unknown", "20261113T130100Z_2", RILEY, {"match": {"person": None, "score": 0.2}})
    riley_clip = put(root, "train", "person.riley", "20261113T130200Z_3", RILEY)
    m = matcher(hass)
    entry = types.SimpleNamespace(options={}, runtime_data=types.SimpleNamespace(matcher=m, trainer=object(), skills=object()))

    class Conn:
        def __init__(self, user):
            self.user, self.refresh_token_id, self.out, self.err = user, None, None, None
        def send_result(self, i, r=None): self.out = r
        def send_error(self, i, code, text): self.err = (code, text)
        def async_handle_exception(self, msg, err): self.err = ("exception", repr(err))

    async def done(c):                                    # websocket commands answer from a background task
        for _ in range(200):
            if c.out is not None or c.err is not None:
                return
            await asyncio.sleep(0.01)

    admin = types.SimpleNamespace(id="u-admin", is_admin=True)
    riley = types.SimpleNamespace(id="u-riley", is_admin=False)
    monkeypatch.setattr(voice_panel, "_entry", lambda h: entry)
    monkeypatch.setattr(voice_panel, "async_sign_path", lambda hass, path, exp, refresh_token_id=None: path + "?authSig=x")

    c = Conn(admin)
    voice_panel.ws_clips(hass, c, {"id": 1, "limit": 100})
    await done(c)
    assert c.err is None, c.err
    assert {x["id"] for x in c.out["clips"]} == {"test~jordan~20261113T130000Z_1", "test~unknown~20261113T130100Z_2",
                                                "train~riley~20261113T130200Z_3"}
    assert c.out["clips"][0]["url"].startswith("/api/better_assistant/voice_clip/")

    c = Conn(riley)                                       # not an admin: her own clips and unassigned ones
    voice_panel.ws_clips(hass, c, {"id": 2, "limit": 100})
    await done(c)
    assert c.err is None, c.err
    assert {x["id"] for x in c.out["clips"]} == {"test~unknown~20261113T130100Z_2", "train~riley~20261113T130200Z_3"}
    assert [p["person"] for p in c.out["people"]] == ["person.riley"]
    c.out = c.err = None
    voice_panel.ws_clip_action(hass, c, {"id": 3, "action": "assign", "clip": "test~unknown~20261113T130100Z_2",
                                         "person": "person.jordan"})
    await done(c)
    assert c.err[0] == "unauthorized"                     # can't label someone else's voice

    c = Conn(riley)                                       # "That was me"
    c.out = c.err = None
    voice_panel.ws_clip_action(hass, c, {"id": 4, "action": "assign", "clip": "test~unknown~20261113T130100Z_2",
                                         "person": "person.riley"})
    await done(c)
    moved = root / "test" / "riley" / "20261113T130100Z_2.wav"
    assert c.err is None and moved.exists() and not unknown.exists()
    meta = json.loads(moved.with_suffix(".json").read_text())
    assert meta["person"] == meta["confirmed"] == "person.riley"
    assert len({p["person"]: p for p in m.prints}["person.riley"]["clips"]) == 2      # learned from it

    c = Conn(admin)                                       # "Someone else / the TV", then delete
    c.out = c.err = None
    voice_panel.ws_clip_action(hass, c, {"id": 5, "action": "assign", "clip": "test~jordan~20261113T130000Z_1",
                                         "person": "other"})
    await done(c)
    other = root / "other" / "other" / "20261113T130000Z_1.wav"
    assert other.exists() and not jordan_clip.exists()
    c.out = c.err = None
    voice_panel.ws_clip_action(hass, c, {"id": 6, "action": "delete", "clip": "other~other~20261113T130000Z_1"})
    await done(c)
    assert not other.exists() and not other.with_suffix(".json").exists()

    c.out = c.err = None
    voice_panel.ws_clip_action(hass, c, {"id": 7, "action": "delete_person", "person": "person.riley"})
    await done(c)
    assert not riley_clip.exists() and not moved.exists()

    assert vmf.clip_path(root, "train~..~x") is None and vmf.clip_path(root, "nope") is None


async def test_skills_use_voice_match_when_no_one_is_signed_in(hass):
    from homeassistant.components.conversation import ConversationInput
    from homeassistant.core import Context
    from custom_components.better_assistant.skills import Skills
    m = matcher(hass)
    skills = Skills.__new__(Skills)
    skills.hass, skills.entry = hass, m.entry
    ui = ConversationInput(text="x", context=Context(), conversation_id="c", device_id="d", satellite_id=None,
                           language="en", agent_id="conversation.x")
    assert skills.speaker_person(ui) is None                                   # two people, nobody recognised
    m._last = (vm.Match("person.riley", 0.6), time.time())
    assert skills.speaker_person(ui) == "person.riley"
    signed_in = ConversationInput(text="x", context=Context(user_id="u-jordan"), conversation_id="c", device_id="d",
                                  satellite_id=None, language="en", agent_id="conversation.x")
    assert skills.speaker_person(signed_in) == "person.jordan"                    # the app's login still wins


async def test_who_am_i(hass):
    from homeassistant.components.conversation import ConversationInput
    from homeassistant.core import Context
    from custom_components.better_assistant.core.features import WHO_SIGNED_IN, WHO_UNKNOWN, WHO_UNSURE
    from custom_components.better_assistant.core.intents import recognize
    from custom_components.better_assistant.skills import Skills
    for text in ("who am I", "do you know who I am", "do you recognise my voice", "who's talking"):
        assert recognize(text, ["jordan"]).intent == "WhoAmI", text
    m = matcher(hass)
    m.entry.options = {"voice_training": True, "voice_match": True}
    skills = Skills.__new__(Skills)
    skills.hass, skills.entry = hass, m.entry

    def ui(user=None, voice=True):
        return ConversationInput(text="who am i", context=Context(user_id=user), conversation_id="c",
                                 device_id="d" if voice else None, satellite_id=None, language="en", agent_id="x")
    ask = lambda u: skills._h_who_am_i({}, u)
    assert await ask(ui()) == "Nobody has taught me their voice yet. You can in the Better Assistant app, on the Voice page."
    m.prints = [{"person": "person.jordan"}]
    m._last = (vm.Match("person.jordan", 0.62), time.time())
    heard = [await ask(ui()) for _ in range(30)]
    assert all("Jordan" in r for r in heard) and len(set(heard)) > 3        # worded differently each time
    assert all(a != b for a, b in zip(heard, heard[1:]))                 # never the same twice in a row
    m._last = (vm.Match(None, 0.42, "person.riley"), time.time())
    unsure = await ask(ui())
    assert unsure in [line.format(name="Riley") for line in WHO_UNSURE]
    m._last = (vm.Match(None, 0.05, "person.jordan"), time.time())
    assert await ask(ui()) in WHO_UNKNOWN
    assert await ask(ui(user="u-riley", voice=False)) in [line.format(name="Riley") for line in WHO_SIGNED_IN]
    assert (await ask(ui(voice=False))).startswith("I can only tell who you are by your voice")
    m.entry.options = {"voice_training": True}
    assert (await ask(ui())).startswith("I don't know voices yet")


async def test_turning_voice_match_off_deletes_unlabelled_everyday_recordings(hass):
    root = vmf.voice_dir(hass)
    train = put(root, "train", "person.jordan", "20261113T100000Z_1", JORDAN)
    labelled = put(root, "test", "person.jordan", "20261113T100100Z_2", JORDAN, {"confirmed": "person.jordan"})
    loose = put(root, "test", "unknown", "20261113T100200Z_3", JORDAN)
    assert vmf.delete_everyday(root) == 1
    assert train.exists() and labelled.exists() and not loose.exists()
    assert not loose.with_suffix(".json").exists() and not loose.with_name(loose.stem + ".emb.npy").exists()


async def test_voice_match_covers_every_assistant_with_its_own_engine(hass, monkeypatch):
    from homeassistant.components import assist_pipeline
    from homeassistant.helpers import entity_registry as er
    from custom_components.better_assistant import voice_training as vt
    from custom_components.better_assistant.store import BetterAssistantStore
    reg = er.async_get(hass)
    reg.async_get_or_create("stt", "wyoming", "w1", suggested_object_id="faster_whisper")
    reg.async_get_or_create("stt", "cloud", "c1", suggested_object_id="home_assistant_cloud")
    reg.async_get_or_create("stt", "better_assistant", "e_stt", suggested_object_id="better_assistant_speech_to_text")
    reg.async_get_or_create("stt", "better_assistant", "e_stt_via_stt.faster_whisper",
                            suggested_object_id="better_assistant_via_faster_whisper")
    reg.async_get_or_create("stt", "better_assistant", "e_stt_via_stt.home_assistant_cloud",
                            suggested_object_id="better_assistant_via_home_assistant_cloud")
    pipes = {"p1": types.SimpleNamespace(id="p1", name="Better Assistant", stt_engine="stt.faster_whisper"),
             "p2": types.SimpleNamespace(id="p2", name="Ask anything", stt_engine="stt.better_assistant_speech_to_text"),
             "p3": types.SimpleNamespace(id="p3", name="Cloud", stt_engine="stt.home_assistant_cloud")}

    async def update(hass, pipeline, **changes):
        pipeline.stt_engine = changes["stt_engine"]
    monkeypatch.setattr(assist_pipeline, "async_get_pipeline", lambda hass, pid=None: pipes[pid])
    monkeypatch.setattr(assist_pipeline, "async_update_pipeline", update)
    monkeypatch.setattr(vt, "pipelines", lambda hass: [(p.id, p.name, p.stt_engine) for p in pipes.values()])
    store = BetterAssistantStore(hass, "e")
    await store.async_load()
    entry = types.SimpleNamespace(entry_id="e", runtime_data=types.SimpleNamespace(store=store))

    await vt.async_cover_pipelines(hass, entry, True)
    assert pipes["p1"].stt_engine == "stt.better_assistant_via_faster_whisper"
    assert pipes["p3"].stt_engine == "stt.better_assistant_via_home_assistant_cloud"
    assert pipes["p2"].stt_engine == "stt.better_assistant_speech_to_text"          # already ours: left alone
    await vt.async_cover_pipelines(hass, entry, False)
    assert pipes["p1"].stt_engine == "stt.faster_whisper" and pipes["p3"].stt_engine == "stt.home_assistant_cloud"
    assert pipes["p2"].stt_engine == "stt.better_assistant_speech_to_text" and store.data["vm_covered"] == {}


async def test_label_or_delete_many_recordings_at_once(hass, monkeypatch):
    root = vmf.voice_dir(hass)
    a = put(root, "test", "unknown", "20261114T010000Z_1", JORDAN)
    b = put(root, "test", "unknown", "20261114T010100Z_2", JORDAN)
    c = put(root, "test", "unknown", "20261114T010200Z_3", RILEY)
    m = matcher(hass)
    entry = types.SimpleNamespace(options={}, runtime_data=types.SimpleNamespace(matcher=m, trainer=object(), skills=object()))
    monkeypatch.setattr(voice_panel, "_entry", lambda h: entry)

    class Conn:
        user, refresh_token_id, out, err = types.SimpleNamespace(id="u-admin", is_admin=True), None, None, None
        def send_result(self, i, r=None): self.out = r
        def send_error(self, i, code, text): self.err = (code, text)

    conn = Conn()
    voice_panel.ws_clip_action(hass, conn, {"id": 1, "action": "assign", "person": "person.jordan",
                                            "clips": ["test~unknown~20261114T010000Z_1", "test~unknown~20261114T010100Z_2"]})
    for _ in range(200):
        if conn.out is not None or conn.err:
            break
        await asyncio.sleep(0.01)
    assert conn.err is None and not a.exists() and not b.exists()
    assert (root / "test" / "jordan" / "20261114T010000Z_1.wav").exists() and (root / "test" / "jordan" / "20261114T010100Z_2.wav").exists()
    conn = Conn()
    voice_panel.ws_clip_action(hass, conn, {"id": 2, "action": "delete",
                                            "clips": ["test~unknown~20261114T010200Z_3", "test~jordan~20261114T010000Z_1"]})
    for _ in range(200):
        if conn.out is not None or conn.err:
            break
        await asyncio.sleep(0.01)
    assert conn.err is None and not c.exists() and not (root / "test" / "jordan" / "20261114T010000Z_1.wav").exists()


def test_skill_mixins_never_shadow_each_other():
    """Skills, HouseSkills and SecuritySkills share one object: a method of the same name in two of them
    silently replaces the other (a "who am I" helper once broke every bed command this way)."""
    from custom_components.better_assistant.house import HouseSkills
    from custom_components.better_assistant.security import SecuritySkills
    from custom_components.better_assistant.skills import Skills

    def own(cls):
        return {n for n in vars(cls) if not (n.startswith("__") and n.endswith("__"))}
    assert not own(Skills) & own(HouseSkills)
    assert not own(Skills) & own(SecuritySkills)
    assert not own(HouseSkills) & own(SecuritySkills)
