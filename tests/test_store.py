"""The file: damage, another version, and a kill in the middle."""

import os
import signal
import sqlite3
import subprocess
import sys
import time

import pytest

from front_door.record import Record
from front_door.store import Store, StoreError
from front_door.tries import Tries


def test_a_change_is_whole_or_not_there(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(RuntimeError), store.change() as database:
        database.execute("INSERT INTO closed VALUES (1, 5)")
        with store.change():
            database.execute("INSERT INTO tries (at, address) VALUES (1, 'a')")
        raise RuntimeError
    assert store.database.execute(
        "SELECT (SELECT count(*) FROM closed) + (SELECT count(*) FROM tries)"
    ).fetchone() == (0,)
    store.close()


def test_a_damaged_file_lets_nobody_in(tmp_path):
    Store(tmp_path).close()
    file = tmp_path / "door.sqlite3"
    file.write_bytes(b"this is not a database" * 100)
    with pytest.raises(StoreError, match="setup --again"):
        Store(tmp_path)


def test_a_file_of_a_newer_version_is_left_alone(tmp_path):
    store = Store(tmp_path)
    store.database.execute("PRAGMA user_version = 99")
    store.close()
    with pytest.raises(StoreError, match="newer"):
        Store(tmp_path)


def test_opening_it_twice_changes_nothing(tmp_path):
    one = Store(tmp_path)
    Record(one).add("set-up", 1.0)
    two = Store(tmp_path)
    assert [event.kind for event in Record(two).since(0)] == ["set-up"]
    one.close()
    two.close()


GUESSER = """
import sys, pathlib
from front_door.store import Store
from front_door.record import Record
from front_door.tries import Tries, PausedError
store = Store(pathlib.Path(sys.argv[1]))
tries = Tries(store, Record(store))
for number in range(10**9):
    try:
        tries.begin(f"10.0.{number // 5 // 250}.{number // 5 % 250}", 1000.0 + number * 200)
    except PausedError:
        pass
    print(number, flush=True)
"""


def test_a_kill_in_the_middle_forgets_no_try(tmp_path):
    """Killed twenty times while it counts: every try that was allowed is in the file, and the file is whole."""
    for _ in range(20):
        folder = tmp_path / str(time.monotonic_ns())
        process = subprocess.Popen(
            [sys.executable, "-c", GUESSER, str(folder)],
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "PYTHONPATH": "src"},
        )
        last = [process.stdout.readline() for _ in range(7)][-1]
        process.send_signal(signal.SIGKILL)
        rest = process.stdout.read().split()
        process.wait()
        done = int(rest[-1] if rest else last) + 1
        store = Store(folder)
        assert store.database.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        wrong, pauses = store.database.execute("SELECT sum(wrong), sum(pauses) FROM addresses").fetchone()
        assert done <= wrong + 5 * pauses <= done + 1
        paused = Tries(store, Record(store)).blocked(1000.0 + 4 * 200)
        assert paused[-1].address == "10.0.0.0"
        store.close()


def test_the_mode_of_a_file_that_was_open_to_others_is_repaired(tmp_path):
    folder = tmp_path / "data"
    Store(folder).close()
    (folder / "door.sqlite3").chmod(0o644)
    folder.chmod(0o755)
    Store(folder).close()
    assert (
        folder / "door.sqlite3"
    ).stat().st_mode & 0o777 == 0o600 and folder.stat().st_mode & 0o777 == 0o700
    assert sqlite3.sqlite_version_info >= (3, 37), "STRICT tables"
