"""Who is inside: one session for each device that has logged in. Only the hash of its token is kept."""

import hashlib
import secrets
from dataclasses import dataclass

from front_door.store import Store

DAY = 24 * 3600
UNUSED_SECONDS = 30 * DAY
LONGEST_SECONDS = 90 * DAY
FRESH_SECONDS = 10 * 60
WRITTEN_EVERY_SECONDS = 3600
COOKIE = "__Host-front-door"


@dataclass(frozen=True)
class Session:
    """A device that has logged in. `confirmed_at` is when the owner last showed the face or the password."""

    id: int
    device: str
    address: str
    created_at: float
    used_at: float
    confirmed_at: float

    @property
    def until(self) -> float:
        """When it ends if it is not used again: after 30 days, and 90 days after the login in any case."""
        return min(self.used_at + UNUSED_SECONDS, self.created_at + LONGEST_SECONDS)

    def is_fresh(self, now: float) -> bool:
        """Whether the owner has confirmed within the last ten minutes."""
        return 0 <= now - self.confirmed_at < FRESH_SECONDS


class Sessions:
    """The table `sessions`."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def begin(self, device: str, address: str, now: float) -> str:
        """Let a device in, and return its token: the only time that anybody sees it."""
        token = secrets.token_urlsafe(32)
        with self._store.change() as database:
            database.execute(
                "DELETE FROM sessions WHERE min(used_at + ?, created_at + ?) <= ?",
                (UNUSED_SECONDS, LONGEST_SECONDS, now),
            )
            database.execute(
                "INSERT INTO sessions (token_hash, device, address, created_at, used_at, confirmed_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (_digest(token), device, address, now, now, now),
            )
        return token

    def find(self, token: str | None, now: float) -> Session | None:
        """The session with this token, while it lasts. It is looked up by its hash, so that the time this takes says
        nothing about the token."""
        return self._one("token_hash = ?", _digest(token), now) if token else None

    def lasts(self, session_id: int, now: float) -> bool:
        """Whether the session is still there."""
        return self._one("id = ?", session_id, now) is not None

    def used(self, session: Session, address: str, now: float) -> bool:
        """The session was used. Written once an hour; True when it was, and the cookie should be sent again."""
        if now - session.used_at < WRITTEN_EVERY_SECONDS:
            return False
        with self._store.change() as database:
            database.execute(
                "UPDATE sessions SET used_at = ?, address = ? WHERE id = ?", (now, address, session.id)
            )
        return True

    def confirmed(self, session: Session, now: float) -> None:
        """The owner has shown the face or the password again."""
        with self._store.change() as database:
            database.execute("UPDATE sessions SET confirmed_at = ? WHERE id = ?", (now, session.id))

    def all(self, now: float) -> list[Session]:
        """Every device that is logged in, the last used first."""
        rows = self._store.database.execute(f"SELECT {_COLUMNS} FROM sessions ORDER BY used_at DESC, id DESC")  # noqa: S608  a constant
        return [session for row in rows if (session := Session(*row)).until > now]

    def end(self, session_id: int) -> str | None:
        """Log one device out, and return its name; None when there is none with this number."""
        with self._store.change() as database:
            row = database.execute(
                "DELETE FROM sessions WHERE id = ? RETURNING device", (session_id,)
            ).fetchone()
        return row[0] if row else None

    def end_all(self) -> int:
        """Log every device out, and return how many there were."""
        with self._store.change() as database:
            return database.execute("DELETE FROM sessions").rowcount

    def _one(self, where: str, value: object, now: float) -> Session | None:
        query = f"SELECT {_COLUMNS} FROM sessions WHERE {where}"  # noqa: S608  constants
        row = self._store.database.execute(query, (value,)).fetchone()
        session = Session(*row) if row else None
        return session if session and session.until > now else None


_COLUMNS = "id, device, address, created_at, used_at, confirmed_at"


def cookie_of(token: str, seconds: float) -> str:
    """The Set-Cookie header for a token; "" and 0 take it away."""
    return f"{COOKIE}={token}; Path=/; Max-Age={max(0, int(seconds))}; Secure; HttpOnly; SameSite=Strict"


def token_in(cookies: list[str]) -> str | None:
    """The token in the Cookie headers, or None. Two different ones are none: a browser cannot send that."""
    parts = [part.strip().partition("=") for header in cookies for part in header.split(";")]
    found = {value for name, _, value in parts if name == COOKIE}
    return found.pop() if len(found) == 1 else None


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", errors="replace")).digest()
