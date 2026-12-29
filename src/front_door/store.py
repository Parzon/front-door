"""The one file with everything the door remembers. Each table is written by one module, named in SCHEMA.

Every change is on the disk before the call returns. The command line may write while the service runs: nothing is
kept in memory that could be old.
"""

import contextlib
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

VERSION = 1
SCHEMA = """
CREATE TABLE owner (name TEXT PRIMARY KEY, value BLOB NOT NULL) STRICT;              -- owner.py
CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash BLOB NOT NULL UNIQUE, device TEXT NOT NULL,
  address TEXT NOT NULL, created_at REAL NOT NULL, used_at REAL NOT NULL, confirmed_at REAL NOT NULL) STRICT;      -- sessions.py
CREATE TABLE passkeys (id BLOB PRIMARY KEY, credential BLOB NOT NULL, counter INTEGER NOT NULL, device TEXT NOT NULL,
  created_at REAL NOT NULL) STRICT;                                                  -- passkeys.py
CREATE TABLE used_challenges (challenge BLOB PRIMARY KEY, until REAL NOT NULL) STRICT;                              -- passkeys.py
CREATE TABLE tries (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, address TEXT NOT NULL) STRICT;          -- tries.py
CREATE TABLE addresses (address TEXT PRIMARY KEY, wrong INTEGER NOT NULL, pauses INTEGER NOT NULL,
  blocked_until REAL NOT NULL, last_at REAL NOT NULL) STRICT;                        -- tries.py
CREATE TABLE closed (id INTEGER PRIMARY KEY CHECK (id = 1), until REAL NOT NULL) STRICT;                            -- tries.py
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL, address TEXT NOT NULL,
  device TEXT NOT NULL, times INTEGER NOT NULL) STRICT;                              -- record.py
CREATE INDEX events_at ON events (at);
"""


class StoreError(Exception):
    """The file cannot be used; the message says what to do."""


class Store:
    """An open file. Use it from one thread."""

    def __init__(self, folder: Path) -> None:
        """Open, or make, the file in `folder`. Only the owner of this machine's account can read either.

        Raises StoreError for a damaged file: then nobody gets in, rather than everybody.
        """
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.chmod(0o700)
        self.file = folder / "door.sqlite3"
        os.close(os.open(self.file, os.O_CREAT | os.O_RDWR, 0o600))
        self.file.chmod(0o600)  # the two files that SQLite adds get the same mode
        try:
            self.database = sqlite3.connect(self.file, autocommit=True, timeout=10)
            for setting in ("journal_mode=WAL", "synchronous=FULL", "secure_delete=ON", "trusted_schema=OFF"):
                self.database.execute(f"PRAGMA {setting}")
            if self.database.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("damaged")
            self._upgrade()
        except sqlite3.OperationalError as error:
            raise StoreError(f"{self.file} cannot be opened: {error}") from error
        except sqlite3.DatabaseError as error:
            raise StoreError(
                f"{self.file} is damaged. Nobody can log in. Run: front-door setup --again"
            ) from error

    @contextlib.contextmanager
    def change(self) -> Iterator[sqlite3.Connection]:
        """Everything done inside is written together, or not at all. May be nested: the outermost one counts."""
        if self.database.in_transaction:
            yield self.database
            return
        self.database.execute("BEGIN IMMEDIATE")
        try:
            yield self.database
        except BaseException:
            self.database.execute("ROLLBACK")
            raise
        self.database.execute("COMMIT")

    def close(self) -> None:
        """Close the file."""
        self.database.close()

    def _upgrade(self) -> None:
        with self.change() as database:
            version = database.execute("PRAGMA user_version").fetchone()[0]
            if version > VERSION:
                raise StoreError(f"{self.file} was written by a newer front-door")
            if version == 0:
                for statement in _statements(SCHEMA):
                    database.execute(statement)
                database.execute(f"PRAGMA user_version = {VERSION}")


def put_aside(folder: Path, name: str) -> None:
    """Keep a damaged file under another name, so that a new one can be made."""
    for ending in ("", "-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            (folder / f"door.sqlite3{ending}").rename(folder / f"door.damaged-{name}.sqlite3{ending}")


def _statements(script: str) -> list[str]:
    """The statements one by one: executescript would end the transaction."""
    plain = "\n".join(line.partition("--")[0] for line in script.splitlines())
    return [statement for part in plain.split(";") if (statement := part.strip())]
