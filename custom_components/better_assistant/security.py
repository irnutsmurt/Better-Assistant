"""Optional voice passphrase for opening locks, garage doors and gates, and for ending guest mode.

The passphrase lives in the config entry options and is never logged or spoken. With the door toggle
on, the doors stay hidden from Assist (Home Assistant's own "open the garage door" would otherwise
skip this agent), and the integration's own phrases open them after a passphrase check: either in
one go ("open the garage door, passphrase …") or by asking for it on the speaker."""
from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, OPT_SECURITY
from .core.security import Attempts, matches, normalize, say_not_heard, say_oneshot_help, say_wait, say_wrong

_LOGGER = logging.getLogger(__name__)
PENDING_SECONDS = 60
GUEST_ADMIN_ONLY = ("Guest mode can only be turned off by an administrator, in the Better Assistant app. "
                    "Set a voice passphrase there to turn it off by voice.")
SECURITY_DEFAULTS = {"passphrase": "", "require_doors": True, "require_guest": True, "owner": None}


class SecuritySkills:
    """Mixed into Skills."""

    # ------------------------------------------------------------ settings
    def security(self) -> dict[str, Any]:
        return {**SECURITY_DEFAULTS, **(self.entry.options.get(OPT_SECURITY) or {})}

    def _secret(self) -> str:
        return str(self.security().get("passphrase") or "")

    def doors_protected(self) -> bool:
        """Opening locks, garage doors and gates by voice is protected (the default): with a passphrase it needs
        the passphrase, without one it isn't possible by voice (the app still opens them)."""
        return bool(self.security()["require_doors"])

    def doors_need_passphrase(self) -> bool:
        return bool(self._secret()) and self.doors_protected()

    def guest_protected(self) -> bool:
        """Ending guest mode is protected (the default). With a passphrase, it ends by voice with the
        passphrase; without one, only an administrator can end it, in the Better Assistant app."""
        return bool(self.security()["require_guest"])

    def guest_needs_passphrase(self) -> bool:
        return bool(self._secret()) and self.guest_protected()

    def guest_switch(self) -> str | None:
        return er.async_get(self.hass).async_get_entity_id("switch", DOMAIN, f"{self.entry.entry_id}_guest_mode")

    @callback
    def apply_door_hiding(self) -> None:
        """Keep the protected doors hidden from Assist while voice opening needs the passphrase."""
        doors = self.protected_doors()
        if self.doors_protected():
            self.hide_from_assist(doors, "voice_lock")
            self.unhide_from_assist("voice_lock", keep=set(doors))
        else:
            self.unhide_from_assist("voice_lock")
        # Home Assistant's own agent would turn the guest mode switch off with no passphrase
        switch = self.guest_switch()
        if switch and self.guest_protected():
            self.hide_from_assist([switch], "guest_passphrase")
        else:
            self.unhide_from_assist("guest_passphrase")

    @callback
    def notify_security_changes(self) -> None:
        """Say once, in Home Assistant's notifications, when the 0.2.12 door default changes what this home can do
        by voice: doors found, no passphrase, and no earlier explicit choice."""
        if self.store.data.get("told_door_default") or not self.protected_doors() or self._secret():
            return
        if "require_doors" in (self.entry.options.get(OPT_SECURITY) or {}):
            return                                            # the owner chose explicitly: nothing changed for them
        from homeassistant.components import persistent_notification  # noqa: PLC0415
        persistent_notification.async_create(
            self.hass,
            "Locks, garage doors and gates no longer open by voice until you set a voice passphrase (closing and "
            "locking still work). Before, Home Assistant's default exposure let anyone who could talk to a speaker "
            "open a garage door. Set a passphrase, or turn this protection off, in Settings > Devices & services > "
            "Better Assistant > Configure > Security. Network and server power is also no longer switched off by voice.",
            title="Better Assistant: doors are now protected by default",
            notification_id=f"{DOMAIN}_door_default")
        self.store.data["told_door_default"] = True
        self.store.changed()

    def door_names(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for eid in self.protected_doors():
            for name in self._names_for(eid):
                out[name] = eid
                for suffix in (" lock", " door lock", " door", " opener"):
                    if name.endswith(suffix) and len(name) > len(suffix) + 2:
                        out.setdefault(name[: -len(suffix)], eid)
        return out

    # ------------------------------------------------------------ attempts and pending questions
    def _attempts(self) -> Attempts:
        return Attempts.from_dict(self.store.data.get("security_attempts"))

    def _save_attempts(self, attempts: Attempts) -> None:
        self.store.data["security_attempts"] = attempts.to_dict()
        self.store.changed()

    def _pending(self) -> dict:
        if not hasattr(self, "_pending_questions"):
            self._pending_questions: dict[str, dict] = {}
        return self._pending_questions

    def _speaker_key(self, user_input) -> str | None:
        return self.satellite_for(user_input) if (user_input.device_id or getattr(user_input, "satellite_id", None)) \
            else None

    def has_pending(self, user_input) -> bool:
        key = self._speaker_key(user_input)
        p = self._pending().get(key or "")
        return bool(p) and p["until"] > time.time()

    async def answer_pending(self, text: str, user_input) -> str:
        """The reply to "What's the passphrase?" on the same speaker."""
        key = self._speaker_key(user_input) or ""
        pending = self._pending().pop(key, None)
        if not pending:
            return ""
        if not normalize(text):
            return say_not_heard(self._what_stays(pending["action"]))
        return await self._check(text, pending["action"], user_input)

    # ------------------------------------------------------------ the check
    def _what_stays(self, action: tuple) -> str:
        if action[0] == "guest":
            return "guest mode stays on"
        name = self._friendly(action[1]).lower()
        return f"the {name} stays {'locked' if action[1].startswith('lock.') else 'closed'}"

    async def _owner_notice(self, message: str) -> None:
        owner = self.security().get("owner")
        if owner:
            await self.notify(owner, "Voice passphrase", message)

    async def _check(self, phrase: str, action: tuple, user_input=None) -> str:
        attempts = self._attempts()
        now = time.time()
        if (wait := attempts.locked_for(now)):
            return say_wait(wait)
        what = "end guest mode" if action[0] == "guest" else f"open the {self._friendly(action[1]).lower()}"
        if matches(phrase, self._secret()):
            attempts.succeeded()
            self._save_attempts(attempts)
            await self._owner_notice(f"Passphrase accepted to {what}.")
            return await self._do(action, user_input)
        lock = attempts.failed(now)
        self._save_attempts(attempts)
        await self._owner_notice(f"Wrong passphrase given to {what}." +
                                 (f" Voice unlocking paused for {lock} seconds." if lock else ""))
        return say_wrong(self._what_stays(action), lock)

    async def _do(self, action: tuple, user_input=None) -> str:
        if action[0] == "guest":
            await self.set_guest(False)
            return "Guest mode is off."
        eid = action[1]
        name = self._friendly(eid).lower()
        context = getattr(user_input, "context", None)
        if eid.startswith("lock."):
            if await self._call("lock", "unlock", {"entity_id": eid}, context):
                return f"Okay, unlocking the {name}."
            return f"Sorry, the {name} didn't unlock. Check it in Home Assistant."
        if await self._call("cover", "open_cover", {"entity_id": eid}, context):
            return f"Okay, opening the {name}."
        return f"Sorry, the {name} didn't open. Check it in Home Assistant."

    async def _ask_or_explain(self, action: tuple, user_input, command: str) -> str:
        key = self._speaker_key(user_input)
        if not key:                                            # app or typed chat: no follow-up turn
            return say_oneshot_help(command)
        self._pending()[key] = {"action": action, "until": time.time() + PENDING_SECONDS}
        self.followup = True                                   # keep listening for the answer
        return "What's the passphrase to end guest mode?" if action[0] == "guest" else \
            f"What's the passphrase to open the {self._friendly(action[1]).lower()}?"

    # ------------------------------------------------------------ intents
    async def _h_door_open(self, slots, user_input) -> str:
        eid = slots.get("door")
        if eid not in self.protected_doors():
            return "I don't know that door."
        action = ("door", eid)
        if self.doors_protected() and not self._secret():
            return (f"Opening the {self._friendly(eid).lower()} by voice needs a voice passphrase. Set one in the "
                    "Better Assistant app, or open it there.")
        if not self.doors_need_passphrase():
            # No passphrase: open only what the owner exposed to Assist, and never for a guest
            if self.guest_on():
                return f"Sorry, I can't open the {self._friendly(eid).lower()} while guest mode is on."
            if not async_should_expose(self.hass, "conversation", eid):
                return (f"Sorry, I can't open the {self._friendly(eid).lower()} by voice. Set a voice passphrase in "
                        "Better Assistant, or expose it to Assist.")
            return await self._do(action, user_input)
        if slots.get("passphrase") is not None:
            return await self._check(slots["passphrase"], action, user_input)
        if (wait := self._attempts().locked_for(time.time())):
            return say_wait(wait)
        return await self._ask_or_explain(action, user_input, f"open the {self._friendly(eid).lower()}")

    async def _h_door_close(self, slots, user_input) -> str:
        eid = slots.get("door")
        if eid not in self.protected_doors():
            return "I don't know that door."
        name = self._friendly(eid).lower()
        context = getattr(user_input, "context", None)
        if eid.startswith("lock."):
            if await self._call("lock", "lock", {"entity_id": eid}, context):
                return f"Okay, locking the {name}."
            return f"Sorry, the {name} didn't lock. Check it in Home Assistant."
        if await self._call("cover", "close_cover", {"entity_id": eid}, context):
            return f"Okay, closing the {name}."
        return f"Sorry, the {name} didn't close. Check it in Home Assistant."

    async def _h_doors_status(self, slots, user_input) -> str:
        """"Are the doors locked?": every lock, garage door and gate."""
        states = [(self._friendly(e).lower(), st.state.replace("_", " ")) for e in self.protected_doors()
                  if (st := self.hass.states.get(e))]
        if not states:
            return "I don't know of any locks or garage doors."
        insecure = [(n, s) for n, s in states if s not in ("locked", "closed")]
        if not insecure:
            return "Yes, everything's " + ("locked and closed." if len(states) > 1 else f"{states[0][1]}.")
        return " ".join(f"The {n} is {s}." for n, s in insecure)

    async def _h_door_status(self, slots, user_input) -> str:
        eid = slots.get("door")
        st = self.hass.states.get(eid or "")
        if not st:
            return "I don't know that door."
        return f"The {self._friendly(eid).lower()} is {st.state.replace('_', ' ')}."

    async def _h_guest_off(self, slots, user_input) -> str:
        if not self.guest_on():
            return "Guest mode is already off."
        if not self.guest_protected():
            await self.set_guest(False)
            return "Guest mode is off."
        if not self._secret():
            return GUEST_ADMIN_ONLY
        if slots.get("passphrase") is not None:
            return await self._check(slots["passphrase"], ("guest",), user_input)
        if (wait := self._attempts().locked_for(time.time())):
            return say_wait(wait)
        return await self._ask_or_explain(("guest",), user_input, "turn off guest mode")
