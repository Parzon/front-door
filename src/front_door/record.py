"""What happened at the door: logins, failures, blocks. Never a password, a token or a key."""

from collections import Counter
from dataclasses import dataclass

from front_door.limits import Allowance
from front_door.store import Store

KEPT_SECONDS = 180 * 24 * 3600
JOINED_SECONDS = 3600
MOST_ROWS_PER_HOUR = 200
MANY = "many others"
CHEAP = ("refused", "wrong-passkey", "set-up-refused")
"""What strangers can cause as often as they like. Every line costs a write to the disk, so only some are written at
once; the others are counted and written with the next one."""

KINDS = {
    "set-up": "The password was chosen",
    "set-up-begun": "A new set-up was begun at the server",
    "set-up-refused": "Somebody tried an address for the set-up that does not count",
    "renamed": "The door got another name",
    "login-password": "Logged in with the password",
    "login-passkey": "Logged in with Face ID or a fingerprint",
    "confirmed": "Confirmed again",
    "wrong-password": "Wrong password",
    "wrong-passkey": "A key that is not known here",
    "blocked": "Address blocked for a while",
    "refused": "Tried although blocked",
    "closed": "Password closed for everybody for a while",
    "unblocked": "Address let in again at the server",
    "passkey-added": "Face ID or a fingerprint was added",
    "logged-out": "A device was logged out",
    "logged-out-everywhere": "All devices were logged out",
}


@dataclass(frozen=True)
class Event:
    """One line of the record. `times` counts equal ones that followed within an hour."""

    at: float
    kind: str
    address: str
    device: str
    times: int


class Record:
    """The table `events`."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._writes = Allowance(at_once=60, per_second=1)
        self._held: Counter[str] = Counter()

    def add(self, kind: str, now: float, address: str = "", device: str = "") -> None:
        """Write one down. A flood of them cannot fill the disk: equal ones are counted in one row, and beyond
        MOST_ROWS_PER_HOUR all strangers share one."""
        assert kind in KINDS
        if kind in CHEAP and not self._writes.take("all", now):
            self._held[kind] += 1
            return
        with self._store.change() as database:
            database.execute("DELETE FROM events WHERE at < ?", (now - KEPT_SECONDS,))
            if held := self._held.pop(kind, 0):
                self._write(kind, now, MANY, "", held)
            rows = database.execute(
                "SELECT count(*) FROM events WHERE at > ?", (now - JOINED_SECONDS,)
            ).fetchone()[0]
            self._write(kind, now, address if device or rows < MOST_ROWS_PER_HOUR else MANY, device, 1)

    def _write(self, kind: str, now: float, address: str, device: str, times: int) -> None:
        with self._store.change() as database:
            if not device:
                joined = database.execute(
                    "UPDATE events SET times = times + ? WHERE id = (SELECT id FROM events WHERE at > ? AND kind = ? AND"
                    " address = ? ORDER BY id DESC LIMIT 1)",
                    (times, now - JOINED_SECONDS, kind, address),
                )
                if joined.rowcount:
                    return
            database.execute(
                "INSERT INTO events (at, kind, address, device, times) VALUES (?, ?, ?, ?, ?)",
                (now, kind, address, device, times),
            )

    def since(self, at: float, most: int = 1000) -> list[Event]:
        """The newest first."""
        rows = self._store.database.execute(
            "SELECT at, kind, address, device, times FROM events WHERE at >= ? ORDER BY at DESC, id DESC LIMIT ?",
            (at, most),
        )
        return [Event(*row) for row in rows]
