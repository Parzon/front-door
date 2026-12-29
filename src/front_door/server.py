"""The service: which request gets what. Nothing passes without a session, except the login page and its files."""

import asyncio
import json
import logging
import sqlite3
import time
from collections import Counter
from collections.abc import Callable

from front_door.desk import ROOT, Desk, Reply, Visit, device_of, needs_fresh_login, renewed_cookie
from front_door.head import MOST_HEAD_BYTES, Head, RefusedError, body_length
from front_door.house import House
from front_door.limits import Allowance
from front_door.pages import HOME, INSIDE, LOGIN, OPEN, POLICY, Page
from front_door.passing import MARK, Headers, head_bytes, service_of
from front_door.place import clear
from front_door.relay import SessionEndedError, SilentError, relay
from front_door.sessions import Session, token_in
from front_door.visitor import name_of, visitor_of
from front_door.wire import SMALL, Patience, Wire

MOST_CONNECTIONS = 1500
"""When there are more, the connection that has served no session for the longest time makes room."""

MOST_AT_ONCE_PER_SESSION = 128
MOST_BODY_BYTES = 30_000_000
"""What the speech service takes: five minutes of sound."""

JSON = "application/json; charset=utf-8"

log = logging.getLogger(__name__)


class Door:
    """Answers connections. `clock` gives seconds since 1970."""

    def __init__(
        self,
        house: House,
        clock: Callable[[], float] = time.time,
        patience: Patience | None = None,
        desk: Desk | None = None,
    ) -> None:
        self._house, self._settings, self._clock = house, house.settings, clock
        self._patience = patience or Patience()
        self._desk = desk or Desk(house, clock, time.monotonic)
        self._strangers = Allowance(at_once=120, per_second=2)
        self._owners = Allowance(at_once=1200, per_second=30)
        self._running: Counter[int] = Counter()
        self._connections: set[asyncio.Task[None]] = set()
        self._loose: dict[asyncio.Task[None], None] = {}
        """Those that serve no session at the moment, the oldest first."""
        paths = [service.path for service in self._settings.services if service.path != "/"]
        self._places: Headers = tuple((f"{MARK}-{path.strip('/').title()}", path) for path in paths)
        is_https = self._settings.origin.startswith("https:")
        self._https: Headers = (("Strict-Transport-Security", "max-age=31536000"),) if is_https else ()

    async def listen(self) -> asyncio.Server:
        """Begin to answer on the socket, or on a port of 127.0.0.1, and nowhere else: that is why the visitor's address
        may be believed."""
        if self._settings.port is None:
            path = self._settings.socket
            clear(path)
            server = await asyncio.start_unix_server(
                self._connected, path, limit=MOST_HEAD_BYTES, backlog=MOST_CONNECTIONS
            )
            path.chmod(0o600)
            return server
        return await asyncio.start_server(
            self._connected, "127.0.0.1", self._settings.port, limit=MOST_HEAD_BYTES, backlog=MOST_CONNECTIONS
        )

    async def stop(self) -> None:
        """End every connection."""
        for task in list(self._connections):
            task.cancel()
        await asyncio.gather(*self._connections, return_exceptions=True)

    async def _connected(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task
        self._make_room()
        self._connections.add(task)
        self._loose[task] = None
        wire = Wire(reader, writer, self._patience)
        try:
            while await self._one(wire):
                pass
            await wire.close(linger=True)
        except (ConnectionError, TimeoutError, SessionEndedError):
            writer.transport.abort()
        except asyncio.CancelledError:
            writer.transport.abort()  # the service stops, or somebody else needs the place: this task ends here
        finally:
            self._connections.discard(task)
            self._loose.pop(task, None)

    def _make_room(self) -> None:
        """End the oldest connection without a session when there are too many. Somebody who sends half a request and
        waits is always older than the owner, who sends a whole one."""
        if len(self._connections) < MOST_CONNECTIONS or not self._loose:
            return
        oldest = next(iter(self._loose))
        del self._loose[oldest]
        self._connections.discard(oldest)
        oldest.cancel()

    async def _one(self, wire: Wire) -> bool:
        """Answer one request. True when the connection may bring another one."""
        try:
            head = await wire.next_head()
            if head is None:
                return False
            wire.wants_body = head.method != "HEAD"
            wire.left = body_length(head)
            await self._route(head, wire)
            return (head.get("connection") or "").lower() != "close" and not wire.left
        except (ConnectionError, TimeoutError, SessionEndedError):
            raise
        except RefusedError as error:
            await self._give_up(wire, error.status, str(error))
        except sqlite3.Error:
            log.exception("the file of the door cannot be used: nobody gets in")
            await self._give_up(wire, 503, "Try again later.")
        except Exception:
            log.exception("unexpected error while answering a request")
            await self._give_up(wire, 500, "Something went wrong. See the log of the service.")
        return False

    async def _give_up(self, wire: Wire, status: int, why: str) -> None:
        """Say why, as the last thing on this connection. When an answer has begun already, only end it."""
        if wire.has_answered:
            raise ConnectionResetError("the answer cannot be finished")
        wire.is_last = True
        await self._json(wire, status, {"error": why}, mark="refused")

    async def _route(self, head: Head, wire: Wire) -> None:
        now = self._clock()
        settings = self._settings
        if name_of(head, settings.visitor_header, on_socket=settings.port is None) != settings.host:
            raise RefusedError(403, "this name is not answered here")
        address = visitor_of(head, self._settings.visitor_header)
        origin = head.get("origin")
        if (head.method not in ("GET", "HEAD") or origin is not None) and origin != self._settings.origin:
            raise RefusedError(403, "this request comes from another page")
        token = token_in([value for name, value in head.headers if name == "cookie"])
        session = None if _comes_from_elsewhere(head) else self._house.sessions.find(token, now)
        allowed = self._owners.take(str(session.id), now) if session else self._strangers.take(address, now)
        if not allowed:
            await self._json(
                wire, 429, {"error": "Too many requests. Wait a minute."}, (("Retry-After", "60"),), "refused"
            )
            return
        if head.method == "POST" and head.path.startswith(ROOT) and wire.left <= SMALL:
            await self._ask_desk(head, wire, address, token if session else None)
        elif head.method in ("GET", "HEAD") and head.path in OPEN:
            await self._page(head, wire, OPEN[head.path])
        elif session is None:
            await self._stranger(head, wire)
        else:
            assert token
            task = asyncio.current_task()
            assert task
            self._loose.pop(task, None)
            wire.trust(True)
            try:
                await self._inside(head, wire, session, self._renew(token, session, address, now))
            finally:
                wire.trust(False)
                self._loose[task] = None

    def _renew(self, token: str, session: Session, address: str, now: float) -> Headers:
        """The cookie for another 30 days, once an hour. A disk that takes no writes does not shut the owner out."""
        try:
            if self._house.sessions.used(session, address, now):
                return (("Set-Cookie", renewed_cookie(token, session, now)),)
        except sqlite3.Error as error:
            log.warning("the use of a session could not be written down: %s", error)
        return ()

    async def _stranger(self, head: Head, wire: Wire) -> None:
        """The same for every address, whether there is something behind it or not. The status is 401, so that the
        service worker of an app never keeps the login page as if it were the app."""
        is_page = "/api/" not in head.path and not head.path.startswith("/v1/") and head.path != "/health"
        if head.method in ("GET", "HEAD") and is_page:
            await self._page(head, wire, LOGIN, status=401)
        else:
            await self._json(wire, 401, {"error": "Please log in again."}, mark="login")

    async def _inside(self, head: Head, wire: Wire, session: Session, cookie: Headers) -> None:
        now = self._clock()
        if head.path in INSIDE and head.method != "POST":
            await self._page(head, wire, INSIDE[head.path], cookie=cookie)
            return
        if head.method not in ("GET", "HEAD", "POST") or head.path.startswith(ROOT):
            await self._json(
                wire, 404 if head.path.startswith(ROOT) else 405, {"error": "Nothing is here."}, cookie
            )
            return
        if any(head.path == service.path.rstrip("/") for service in self._settings.services):
            await self._send(
                wire, 308, "text/plain; charset=utf-8", b"", (("Location", f"{head.path}/"), *cookie)
            )
            return
        if wire.left > MOST_BODY_BYTES:
            raise RefusedError(413, "This is too large.")
        service = service_of(head.path, self._settings.services)
        if service.changes_need_fresh_login and head.method == "POST" and not session.is_fresh(now):
            await self._reply(wire, needs_fresh_login())
            return
        if self._running[session.id] >= MOST_AT_ONCE_PER_SESSION:
            await self._json(
                wire, 429, {"error": "Too many requests at once."}, (("Retry-After", "2"), *cookie)
            )
            return
        withheld = () if session.is_fresh(now) else self._settings.fresh_login_agents
        self._running[session.id] += 1
        try:
            await relay(
                head, wire, service, withheld, (*self._places, *self._https, *cookie),
                lambda: self._house.sessions.lasts(session.id, self._clock()),
            )  # fmt: skip
        except SessionEndedError as error:
            if not error.nothing_sent:
                raise
            await self._stranger(head, wire)
        except SilentError as error:
            log.warning("%s", error)
            text = b"The service behind this page does not answer. Try again in a minute."
            await self._send(wire, 502, "text/plain; charset=utf-8", text, cookie)
        finally:
            self._running[session.id] -= 1
            if not self._running[session.id]:
                del self._running[session.id]

    async def _ask_desk(self, head: Head, wire: Wire, address: str, token: str | None) -> None:
        if (head.get("content-type") or "").partition(";")[0].strip().lower() != "application/json":
            raise RefusedError(415, "the body must be JSON")
        body = await wire.small_body(wire.left)
        session = self._house.sessions.find(token, self._clock())  # the body may have taken seconds
        visit = Visit(address, device_of(head.get("user-agent") or ""), session)
        reply = await self._desk.answer(head.path, visit, body)
        if reply:
            await self._reply(wire, reply)
        elif visit.session:
            await self._json(wire, 404, {"error": "Nothing is here."})
        else:
            await self._stranger(head, wire)

    async def _reply(self, wire: Wire, reply: Reply) -> None:
        more: list[tuple[str, str]] = []
        if reply.cookie:
            more.append(("Set-Cookie", reply.cookie))
        if reply.retry_after:
            more.append(("Retry-After", str(reply.retry_after)))
        asks = reply.status == 403 and "login" in reply.value
        mark = "confirm" if asks else "login" if reply.status == 401 else "in"
        await self._json(wire, reply.status, reply.value, tuple(more), mark)

    async def _page(
        self, head: Head, wire: Wire, page: Page, status: int = 200, cookie: Headers = ()
    ) -> None:
        keeps = page.content_type.startswith(("image/", "font/"))
        cache = "private, max-age=86400" if keeps else "no-store, no-transform"
        mark = "in" if head.path == HOME and status == 200 else "login"
        await self._send(wire, status, page.content_type, page.body, cookie, cache, mark)

    async def _json(
        self, wire: Wire, status: int, value: object, headers: Headers = (), mark: str = "in"
    ) -> None:
        await self._send(wire, status, JSON, json.dumps(value).encode("ascii"), headers, mark=mark)

    async def _send(
        self,
        wire: Wire,
        status: int,
        content_type: str,
        body: bytes,
        headers: Headers = (),
        cache: str = "no-store",
        mark: str = "in",
    ) -> None:
        own: Headers = (
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
            ("Cache-Control", cache),
            ("Content-Security-Policy", POLICY),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
            ("Cross-Origin-Resource-Policy", "same-origin"),
            ("Cross-Origin-Opener-Policy", "same-origin"),
            ("Permissions-Policy", "camera=(), geolocation=(), microphone=()"),
            (MARK, mark),
            *((("Connection", "close"),) if wire.left or wire.is_last else ()),
            *(self._places if mark == "in" else ()),
            *self._https,
        )
        await wire.write(head_bytes(status, (*own, *headers)))
        if wire.wants_body:
            await wire.write(body)


def _comes_from_elsewhere(head: Head) -> bool:
    """Whether a page of another site or of a sister site (another name of the same domain, to which the browser gives
    the cookie) asks for something inside itself. Such a request is a stranger's. Opening a link is not one."""
    if head.get("sec-fetch-site") in (None, "same-origin", "none"):
        return False
    return not (head.get("sec-fetch-mode") == "navigate" and head.get("sec-fetch-dest") == "document")
