"""What a request and an answer look like on the other side of the door. Pure."""

from collections.abc import Iterable

from front_door.head import Head
from front_door.settings import Service

type Headers = tuple[tuple[str, str], ...]

NEEDS_LOGIN = "x-needs-login"
"""To a service: the agents that may not be used until the owner has confirmed. From a service, with a 403: ask."""

MARK = "X-Front-Door"
"""On every answer: "in", "login" (log in first) or "confirm" (show the face or the password, then ask again)."""

_TAKEN_IN = frozenset(
    ("accept", "accept-language", "content-type", "content-length", "range", "if-range", "if-none-match",
     "if-modified-since", "user-agent", "x-orchestrator", "x-flight-deck")
)  # fmt: skip
_NOT_LET_OUT = frozenset(
    ("connection", "keep-alive", "proxy-connection", "proxy-authenticate", "te", "trailer", "transfer-encoding", "upgrade",
     "content-length", "server", "date", "set-cookie", "alt-svc", "clear-site-data", "strict-transport-security", "cache-control",
     "cdn-cache-control", "cloudflare-cdn-cache-control", "x-robots-tag", "x-front-door", "x-front-door-panel", NEEDS_LOGIN)
)  # fmt: skip


def service_of(path: str, services: Iterable[Service]) -> Service:
    """Which program answers this address. `services` has the longest path first and "/" last."""
    return next(service for service in services if path.startswith(service.path))


def request_bytes(head: Head, service: Service, needs_login: tuple[str, ...]) -> bytes:
    """The head as `service` gets it. Only headers on a short list are taken along: not the cookie, and nothing that
    claims where the request came from. Host and Origin are the service's own; the real ones were checked before."""
    own = f"127.0.0.1:{service.port}"
    headers = [("Host", own), ("Connection", "close")]
    if head.get("origin") is not None:
        headers.append(("Origin", f"http://{own}"))
    if needs_login:
        headers.append((NEEDS_LOGIN, ",".join(needs_login)))
    headers += [
        (name, value) for name, value in head.headers if name in _TAKEN_IN and head.get(name) is not None
    ]
    target = "/" + head.target.removeprefix(service.path)
    return _bytes(f"{head.method} {target} HTTP/1.1", headers)


def answer_bytes(status: int, headers: Headers, extra: Headers, length: int | None) -> bytes:
    """The head of a service's answer as the visitor gets it. Without a `length` the body comes in chunks."""
    cache = ", ".join(value for name, value in headers if name == "cache-control")
    kept = [(name, value) for name, value in headers if name not in _NOT_LET_OUT]
    framing = ("Transfer-Encoding", "chunked") if length is None else ("Content-Length", str(length))
    has_body_header = status not in (204, 304)
    return head_bytes(
        status, (*kept, ("Cache-Control", private(cache)), *extra, *((framing,) if has_body_header else ()))
    )


def head_bytes(status: int, headers: Iterable[tuple[str, str]]) -> bytes:
    """The head of an answer. What every answer needs so that no cache on the way and no search engine keeps it."""
    always = (
        ("CDN-Cache-Control", "no-store"),
        ("Cloudflare-CDN-Cache-Control", "no-store"),
        ("X-Robots-Tag", "noindex, nofollow, noarchive"),
    )
    return _bytes(f"HTTP/1.1 {status} {_REASONS.get(status, 'Answer')}", (*headers, *always))


def private(cache_control: str) -> str:
    """The same Cache-Control for the browser of the owner alone: a cache on the way would hand it to strangers."""
    parts = [part.strip() for part in cache_control.lower().split(",")]
    kept = [
        part
        for part in parts
        if part and part not in ("public", "private") and not part.startswith("s-maxage")
    ]
    if "no-store" in kept:
        return "no-store"
    return ", ".join(("private", *(kept or ("no-cache",))))


_REASONS = {
    200: "OK", 201: "Created", 204: "No Content", 206: "Partial Content", 304: "Not Modified", 400: "Bad Request",
    401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 408: "Request Timeout", 429: "Too Many Requests",
    500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable",
}  # fmt: skip


def _bytes(first: str, headers: Iterable[tuple[str, str]]) -> bytes:
    lines = [first, *(f"{name}: {value}" for name, value in headers)]
    assert not any("\r" in line or "\n" in line for line in lines)
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
