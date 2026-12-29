"""Tools for the tests: the door in a thread, a service behind it that notes what it gets, and a plain client."""

import asyncio
import json
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from front_door.desk import Desk
from front_door.house import House
from front_door.server import Door
from front_door.settings import Service, Settings
from front_door.wire import Patience

ORIGIN = "https://agent.example.org"
HOST = "agent.example.org"
PASSWORD = "correct horse battery staple"
QUICK = Patience(
    idle=5,
    head=0.4,
    piece=0.4,
    small_body=0.4,
    write=2,
    connect=1,
    answer=3,
    silence=5,
    look=0.05,
    linger=0.3,
)


@dataclass
class Got:
    """An answer."""

    status: int
    headers: list[tuple[str, str]]
    body: bytes
    whole: bool = True

    def get(self, name: str) -> str | None:
        return next((value for key, value in self.headers if key.lower() == name.lower()), None)

    @property
    def json(self) -> dict:
        return json.loads(self.body)

    @property
    def cookie(self) -> str:
        """The cookie as the browser would send it back."""
        return (self.get("set-cookie") or "").partition(";")[0]


@dataclass
class Taken:
    """What the service behind the door has received."""

    first: str
    headers: dict[str, str]
    body: bytes = b""


class Standin:
    """A service that answers with whatever `answer` says: bytes, or a function that uses the socket itself."""

    def __init__(self) -> None:
        self.taken: list[Taken] = []
        self.answer: bytes | Callable[[socket.socket, Taken], None] = plain(b"behind the door")
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(connection,), daemon=True).start()

    def _one(self, connection: socket.socket) -> None:
        with connection:
            raw = b""
            while b"\r\n\r\n" not in raw:
                piece = connection.recv(65536)
                if not piece:
                    return
                raw += piece
            head, _, body = raw.partition(b"\r\n\r\n")
            first, *lines = head.decode("latin-1").split("\r\n")
            taken = Taken(first, {k.lower(): v for k, _, v in (line.partition(": ") for line in lines)}, body)
            self.taken.append(taken)
            answer = self.answer
            if callable(answer):
                answer(connection, taken)
                return
            while len(taken.body) < int(taken.headers.get("content-length", 0)):
                piece = connection.recv(65536)
                if not piece:
                    return
                taken.body += piece
            connection.sendall(answer)

    def close(self) -> None:
        self._socket.close()


def plain(body: bytes, *headers: str, status: str = "200 OK") -> bytes:
    lines = [f"HTTP/1.1 {status}", f"Content-Length: {len(body)}", *headers]
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


@dataclass
class Clock:
    now: float = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Running:
    """The door, answering on `port`."""

    folder: Path
    behind: int
    settings: Settings | None = None
    patience: Patience = QUICK
    clock: Clock = field(default_factory=Clock)
    slept: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.settings = self.settings or Settings(ORIGIN, self.folder, (Service("voice", "/", self.behind),))
        self.settings = replace(self.settings, port=0)
        ready = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run(ready)), daemon=True)
        self._thread.start()
        assert ready.wait(10)

    async def _run(self, ready: threading.Event) -> None:
        async def sleep(seconds: float) -> None:
            self.slept.append(seconds)

        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        house = House(self.settings, self.clock())
        door = Door(house, self.clock, self.patience, Desk(house, self.clock, time.monotonic, sleep))
        server = await door.listen()
        self.port = server.sockets[0].getsockname()[1]
        ready.set()
        await self._stop.wait()
        server.close()
        await door.stop()
        house.close()

    def close(self) -> None:
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)
        assert not self._thread.is_alive()

    def house(self) -> House:
        """The same file, opened a second time, as the command line does it."""
        return House(self.settings, self.clock())

    def raw(self, *pieces: bytes, seconds: float = 10) -> bytes:
        """Send bytes and read until the door closes the connection."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=seconds) as connection:
            for piece in pieces:
                connection.sendall(piece)
            return read_all(connection)

    def ask(
        self,
        method: str,
        target: str,
        body: bytes | None = None,
        headers: dict | None = None,
        address: str = "203.0.113.7",
    ) -> Got:
        """One request as cloudflared would send it."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=90) as connection:
            connection.sendall(request(method, target, body, headers, address))
            return parse(read_all(connection), method)

    def post(
        self, name: str, value: object, cookie: str = "", address: str = "203.0.113.7", **headers: str
    ) -> Got:
        """A question of the door's own pages."""
        more = {"Cookie": cookie} if cookie else {}
        return self.ask(
            "POST", f"/front-door/{name}", json.dumps(value).encode(), {**more, **headers}, address
        )

    def set_up(self) -> str:
        """Choose the password, and return the cookie of the first session."""
        house = self.house()
        code = house.begin_set_up(self.clock())
        house.close()
        answer = self.post("set-up", {"code": code, "password": PASSWORD})
        assert answer.status == 200, answer
        return answer.cookie


def request(
    method: str,
    target: str,
    body: bytes | None = None,
    headers: dict | None = None,
    address: str = "203.0.113.7",
    close: bool = True,
) -> bytes:
    given = {"Host": HOST, "CF-Connecting-IP": address}
    if method not in ("GET", "HEAD"):
        given |= {"Origin": ORIGIN, "Content-Type": "application/json"}
    if body is not None:
        given["Content-Length"] = str(len(body))
    if close:
        given["Connection"] = "close"
    given |= headers or {}
    lines = [f"{method} {target} HTTP/1.1", *(f"{k}: {v}" for k, v in given.items() if v is not None)]
    return "\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + (body or b"")


def read_all(connection: socket.socket) -> bytes:
    raw = b""
    while True:
        try:
            piece = connection.recv(65536)
        except ConnectionError:
            return raw
        if not piece:
            return raw
        raw += piece


def parse(raw: bytes, method: str = "GET") -> Got:
    """One answer. `whole` is False when it was cut off."""
    assert raw, "the door closed the connection without a word"
    head, _, body = raw.partition(b"\r\n\r\n")
    first, *lines = head.decode("latin-1").split("\r\n")
    headers = [(k, v) for k, _, v in (line.partition(": ") for line in lines)]
    got = Got(int(first.split()[1]), headers, body)
    if got.get("transfer-encoding") == "chunked":
        out, whole = b"", False
        while body:
            size, _, body = body.partition(b"\r\n")
            if int(size, 16) == 0:
                whole = True
                break
            out, body = out + body[: int(size, 16)], body[int(size, 16) + 2 :]
        got.body, got.whole = out, whole
    elif method != "HEAD":
        got.whole = len(body) == int(got.get("content-length") or 0)
    return got
