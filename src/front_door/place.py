"""The one place where the door answers: a Unix socket in its own folder, or a port when something needs one.

A port belongs to whoever takes it first. When the door is down, another program could listen on it, and the tunnel
would lead strangers there without a login. The socket lies in a folder that only this program uses and nobody else on
the machine may open, so there is nothing to take by accident.
"""

import contextlib
import fcntl
import stat
from collections.abc import Iterator
from pathlib import Path

LONGEST_PATH = 107
"""What Linux takes for the path of a socket."""


class PlaceError(Exception):
    """The door cannot answer here; the message says why."""


@contextlib.contextmanager
def only_one(folder: Path) -> Iterator[None]:
    """Hold the place while the door is open. A crash gives it back. Raises PlaceError when another door holds it, so
    that a second start never takes the socket away from the one that answers."""
    with (folder / "serve.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise PlaceError(f"front-door runs already with the data in {folder}") from error
        yield


def clear(socket: Path) -> None:
    """Take away the socket that a door left behind when it was killed. Only for the holder of `only_one`. Raises
    PlaceError for anything that is not a socket, and leaves it alone."""
    if len(bytes(socket)) > LONGEST_PATH:
        raise PlaceError(f"{socket} is too long for a socket: choose a shorter folder for data")
    with contextlib.suppress(FileNotFoundError):
        if not stat.S_ISSOCK(socket.lstat().st_mode):
            raise PlaceError(f"{socket} is in the way and is not a socket. Move it away")
        socket.unlink()
