"""The questions that the door's own pages ask: log in, confirm, set up, add a key, list and end devices.

Every one is a POST with JSON to /front-door/..., and is answered here without knowing any sockets.
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from front_door import password as passwords
from front_door.house import House
from front_door.limits import Allowance
from front_door.owner import CodeError
from front_door.passkeys import PasskeyError
from front_door.record import KINDS
from front_door.sessions import LONGEST_SECONDS, UNUSED_SECONDS, Session, cookie_of
from front_door.tries import PausedError

ROOT = "/front-door/"
WRONG_TAKES_SECONDS = 1.0
"""Every login that fails is answered this long after it came, whatever was wrong with it."""

SHOWN_SECONDS = 30 * 24 * 3600
NO = "That did not work."


@dataclass(frozen=True)
class Visit:
    """Who asks: the address, the kind of device, and the session if there is one, looked up after the whole question
    had arrived. No answer below waits between looking at a session and acting on it."""

    address: str
    device: str
    session: Session | None


@dataclass(frozen=True)
class Reply:
    """A status, a value for JSON, and perhaps a new cookie."""

    status: int
    value: dict[str, Any]
    cookie: str | None = None
    retry_after: int | None = None


type _Answer = Callable[[Visit, dict[str, Any]], Awaitable[Reply]]


class Desk:
    """Answers them. `clock` gives seconds since 1970; `timer` seconds that never go back; `sleep` waits."""

    def __init__(
        self,
        house: House,
        clock: Callable[[], float],
        timer: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._house, self._clock, self._timer, self._sleep = house, clock, timer, sleep
        self._one_hash = asyncio.Lock()  # each takes 128 MiB
        self._keys = Allowance(at_once=20, per_second=1 / 30)
        self._for_all: dict[str, _Answer] = {
            "who": self._who,
            "login": self._log_in,
            "passkey/question": self._ask_for_passkey,
            "passkey/login": self._log_in_with_passkey,
            "set-up": self._set_up,
        }
        self._inside: dict[str, _Answer] = {
            "passkey/offer": self._offer_passkey,
            "passkey/add": self._add_passkey,
            "devices": self._devices,
            "end": self._end,
            "end-all": self._end_all,
            "leave": self._leave,
        }

    async def answer(self, path: str, visit: Visit, body: bytes) -> Reply | None:
        """The answer to a POST; None when a stranger asks for anything but the login, and for unknown addresses."""
        name = path.removeprefix(ROOT)
        how = self._for_all.get(name) or (self._inside.get(name) if visit.session else None)
        if how is None:
            return None
        try:
            values = json.loads(body)
        except (ValueError, RecursionError):
            values = None
        return await how(visit, values if isinstance(values, dict) else {})

    async def _who(self, visit: Visit, values: dict[str, Any]) -> Reply:
        """Pages that came from another site were loaded without the cookie; this question has it."""
        return Reply(200, {"inside": visit.session is not None})

    async def _log_in(self, visit: Visit, values: dict[str, Any]) -> Reply:
        began, now = self._timer(), self._clock()
        try:
            counted = self._house.tries.begin(visit.address, now)
        except PausedError as error:
            why = "Too many wrong passwords. Use Face ID, or try again later."
            return Reply(429, {"error": why}, retry_after=error.seconds)
        given = _text(values, "password")
        async with self._one_hash:
            kept = self._house.owner.password_hash()
            right = await asyncio.to_thread(passwords.is_right, given, kept)
        with (
            self._house.store.change()
        ):  # meanwhile the owner may have begun a new set-up, because of this password
            if right and self._house.owner.password_hash() == kept:
                self._house.tries.right(counted)
                return self._welcome(visit, "login-password")
        self._house.tries.wrong(counted, now)
        return await self._wrong(began)

    async def _ask_for_passkey(self, visit: Visit, values: dict[str, Any]) -> Reply:
        return Reply(200, self._house.passkeys.question_for_login(self._clock()))

    async def _log_in_with_passkey(self, visit: Visit, values: dict[str, Any]) -> Reply:
        """Never closed for all, so that strangers cannot lock the owner out: a key cannot be guessed."""
        began = self._timer()
        if not self._keys.take(visit.address, self._clock()):
            return Reply(429, {"error": "Too many tries. Wait a minute."}, retry_after=60)
        try:
            with self._house.store.change():
                self._house.passkeys.check_login(values, self._clock())
                return self._welcome(visit, "login-passkey")
        except PasskeyError:
            self._house.record.add("wrong-passkey", self._clock(), visit.address)
            return await self._wrong(began)

    async def _wrong(self, began: float) -> Reply:
        await self._sleep(max(0.0, WRONG_TAKES_SECONDS - (self._timer() - began)))
        return Reply(401, {"error": NO})

    def _welcome(self, visit: Visit, kind: str) -> Reply:
        """Somebody has shown the password or a key: confirm the session there is, or begin one."""
        now, house = self._clock(), self._house
        has_keys = house.passkeys.count() > 0
        with house.store.change():
            if visit.session and house.sessions.lasts(visit.session.id, now):
                house.sessions.confirmed(visit.session, now)
                house.record.add("confirmed", now, visit.address, visit.device)
                return Reply(200, {"ok": True, "has_keys": has_keys})
            token = house.sessions.begin(visit.device, visit.address, now)
            house.record.add(kind, now, visit.address, visit.device)
        return Reply(200, {"ok": True, "has_keys": has_keys}, cookie_of(token, UNUSED_SECONDS))

    async def _set_up(self, visit: Visit, values: dict[str, Any]) -> Reply:
        house, code, given = self._house, _text(values, "code"), _text(values, "password")
        try:
            house.owner.check_code(code, self._clock())
            if why := passwords.why_not(given, house.settings.name):
                return Reply(400, {"error": why})
            async with self._one_hash:
                kept = await asyncio.to_thread(passwords.hash_of, given)
            with house.store.change():
                house.owner.set_up(code, kept, self._clock())
                house.record.add("set-up", self._clock(), visit.address, visit.device)
                return self._welcome(visit, "login-password")
        except CodeError as error:
            house.record.add("set-up-refused", self._clock(), visit.address)
            return Reply(403, {"error": str(error)})

    async def _offer_passkey(self, visit: Visit, values: dict[str, Any]) -> Reply:
        assert visit.session
        if not visit.session.is_fresh(self._clock()):
            return needs_fresh_login()
        return Reply(200, self._house.passkeys.question_for_adding(visit.session.id, self._clock()))

    async def _add_passkey(self, visit: Visit, values: dict[str, Any]) -> Reply:
        assert visit.session
        now = self._clock()
        if not visit.session.is_fresh(now):
            return needs_fresh_login()
        try:
            self._house.passkeys.add(values, visit.session.id, visit.device, now)
        except PasskeyError:
            return Reply(400, {"error": "This device could not be added."})
        self._house.record.add("passkey-added", now, visit.address, visit.device)
        return Reply(200, {"ok": True})

    async def _devices(self, visit: Visit, values: dict[str, Any]) -> Reply:
        assert visit.session
        now, house = self._clock(), self._house
        devices = [
            {
                "id": one.id, "device": one.device, "address": one.address, "since": one.created_at,
                "used": one.used_at, "until": one.until, "is_this": one.id == visit.session.id,
            }
            for one in house.sessions.all(now)
        ]  # fmt: skip
        came, tried = (
            [
                {
                    "at": one.at,
                    "text": KINDS[one.kind],
                    "address": one.address,
                    "device": one.device,
                    "times": one.times,
                }
                for one in events
            ]
            for events in (
                house.record.came(now - SHOWN_SECONDS, 50),
                house.record.tried(now - SHOWN_SECONDS, 50),
            )
        )
        return Reply(200, {"devices": devices, "came": came, "tried": tried, "keys": house.passkeys.count()})

    async def _end(self, visit: Visit, values: dict[str, Any]) -> Reply:
        number = values.get("id")
        device = self._house.sessions.end(number) if type(number) is int and abs(number) < 2**63 else None
        if device is None:
            return Reply(404, {"error": "This device is not logged in any more."})
        self._house.record.add("logged-out", self._clock(), visit.address, device)
        return Reply(200, {"ok": True})

    async def _end_all(self, visit: Visit, values: dict[str, Any]) -> Reply:
        self._house.sessions.end_all()
        self._house.record.add("logged-out-everywhere", self._clock(), visit.address, visit.device)
        return Reply(200, {"ok": True}, cookie_of("", 0))

    async def _leave(self, visit: Visit, values: dict[str, Any]) -> Reply:
        assert visit.session
        self._house.sessions.end(visit.session.id)
        self._house.record.add("logged-out", self._clock(), visit.address, visit.device)
        return Reply(200, {"ok": True}, cookie_of("", 0))


def needs_fresh_login() -> Reply:
    """The owner is inside, but this needs the face or the password from the last ten minutes."""
    return Reply(403, {"error": "Please confirm that it is you.", "login": "again"})


def renewed_cookie(token: str, session: Session, now: float) -> str:
    """The same cookie for another 30 days, but never beyond the 90 days of the session."""
    return cookie_of(token, min(UNUSED_SECONDS, session.created_at + LONGEST_SECONDS - now))


def device_of(user_agent: str) -> str:
    """The kind of device, in our own words: nothing of what was sent is kept."""
    kinds = ("iPhone", "iPad", "Android", "Macintosh", "Windows", "Linux")
    browsers = {"Edg": "Edge", "CriOS|Chrome": "Chrome", "FxiOS|Firefox": "Firefox", "Safari": "Safari"}
    kind = next((kind for kind in kinds if kind in user_agent), "Unknown device")
    browser = next((name for pattern, name in browsers.items() if re.search(pattern, user_agent)), "")
    return f"{kind.replace('Macintosh', 'Mac')}{', ' if browser else ''}{browser}"


def _text(values: dict[str, Any], key: str) -> str:
    value = values.get(key)
    return value if isinstance(value, str) else ""
