"""Counting wrong passwords: who is blocked, and when the password way is closed for everybody.

A try is counted before the password is looked at and taken back when it was right. So a hundred tries at the same
moment, or a power cut in the middle, are never free.
"""

from dataclasses import dataclass

from front_door.limits import (
    CLOSED_SECONDS,
    LONGEST_PAUSE_SECONDS,
    TRIES_BEFORE_PAUSE,
    TRIES_OF_ALL_PER_HOUR,
    pause_seconds,
)
from front_door.record import Record
from front_door.store import Store

HOUR = 3600
FORGOTTEN_SECONDS = LONGEST_PAUSE_SECONDS + 30 * 24 * HOUR


class PausedError(Exception):
    """No try is allowed now; `seconds` says for how long. `for_all`: not only for this address."""

    def __init__(self, seconds: float, for_all: bool) -> None:
        super().__init__("paused")
        self.seconds, self.for_all = max(1, int(seconds) + 1), for_all


@dataclass(frozen=True)
class Try:
    """A try that was counted; `blocks` when it was the fifth."""

    id: int
    address: str
    blocks: bool


@dataclass(frozen=True)
class Blocked:
    """An address that has to wait."""

    address: str
    until: float


class Tries:
    """The tables `tries`, `addresses` and `closed`."""

    def __init__(self, store: Store, record: Record) -> None:
        self._store, self._record = store, record

    def begin(self, address: str, now: float) -> Try:
        """Count one try of `address`. Raises PausedError, and counts nothing, when it has to wait."""
        paused = None
        with self._store.change() as database:  # the refusal is written down too, so it is raised after this
            paused = self._pause(address, now)
            if paused is None:
                database.execute(
                    "INSERT INTO addresses VALUES (?, 1, 0, 0, ?)"
                    " ON CONFLICT (address) DO UPDATE SET wrong = wrong + 1, last_at = excluded.last_at",
                    (address, now),
                )
                wrong, pauses = database.execute(
                    "SELECT wrong, pauses FROM addresses WHERE address = ?", (address,)
                ).fetchone()
                blocks = wrong >= TRIES_BEFORE_PAUSE
                if blocks:
                    database.execute(
                        "UPDATE addresses SET wrong = 0, pauses = pauses + 1, blocked_until = ? WHERE address = ?",
                        (now + pause_seconds(pauses), address),
                    )
                number = database.execute(
                    "INSERT INTO tries (at, address) VALUES (?, ?)", (now, address)
                ).lastrowid
        if paused:
            raise paused
        assert number is not None
        return Try(number, address, blocks)

    def right(self, one: Try) -> None:
        """The password was right: this try is taken back, and the address begins anew."""
        with self._store.change() as database:
            database.execute("DELETE FROM tries WHERE id = ?", (one.id,))
            database.execute("DELETE FROM addresses WHERE address = ?", (one.address,))

    def wrong(self, one: Try, now: float) -> None:
        """The password was wrong. The counting is done already; this is for the record."""
        with self._store.change():
            self._record.add("wrong-password", now, one.address)
            if one.blocks:
                self._record.add("blocked", now, one.address)

    def blocked(self, now: float) -> list[Blocked]:
        """Who has to wait, the longest first."""
        rows = self._store.database.execute(
            "SELECT address, blocked_until FROM addresses WHERE blocked_until > ? ORDER BY blocked_until DESC",
            (now,),
        )
        return [Blocked(*row) for row in rows]

    def closed_until(self, now: float) -> float | None:
        """Until when nobody may try a password, or None."""
        row = self._store.database.execute("SELECT until FROM closed WHERE until > ?", (now,)).fetchone()
        return row[0] if row else None

    def unblock(self, address: str, now: float) -> bool:
        """Forget what `address` did. False when it was not blocked."""
        with self._store.change() as database:
            found = database.execute(
                "DELETE FROM addresses WHERE address = ? AND blocked_until > ?", (address, now)
            ).rowcount
            if found:
                self._record.add("unblocked", now, address)
        return bool(found)

    def open_again(self) -> None:
        """Allow passwords again for everybody."""
        with self._store.change() as database:
            database.execute("DELETE FROM closed")
            database.execute("DELETE FROM tries")

    def _pause(self, address: str, now: float) -> PausedError | None:
        """Why this address may not try now. Closes the password way when too many have tried."""
        with self._store.change() as database:
            row = database.execute(
                "SELECT blocked_until FROM addresses WHERE address = ?", (address,)
            ).fetchone()
            closed = self.closed_until(now)
            if (row and row[0] > now) or closed:
                self._record.add("refused", now, address)
                return PausedError(
                    (row[0] if row and row[0] > now else closed or now) - now, not (row and row[0] > now)
                )
            database.execute("DELETE FROM tries WHERE at <= ?", (now - HOUR,))
            database.execute(
                "DELETE FROM addresses WHERE max(last_at, blocked_until) < ?", (now - FORGOTTEN_SECONDS,)
            )
            count = database.execute("SELECT count(*) FROM tries").fetchone()[0]
            if count < TRIES_OF_ALL_PER_HOUR:
                return None
            database.execute(
                "INSERT INTO closed VALUES (1, ?) ON CONFLICT (id) DO UPDATE SET until = excluded.until",
                (now + CLOSED_SECONDS,),
            )
            self._record.add("closed", now)
            return PausedError(CLOSED_SECONDS, True)
