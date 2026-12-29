"""Read the head of an HTTP/1.1 message, strictly.

Two programs that understand the same bytes in two ways are what request smuggling lives on. So nothing doubtful is
repaired here: it is refused, and the connection is closed.
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes

MOST_HEAD_BYTES = 32 * 1024
MOST_HEADERS = 100
MOST_TARGET = 4096

_REQUEST = re.compile(rb"([A-Z]{1,16}) (/[\x21-\x7e]*) HTTP/1\.1")
_STATUS = re.compile(rb"HTTP/1\.[01] ([1-5][0-9][0-9])(?: [\t\x20-\x7e\x80-\xff]*)?")
_HEADER = re.compile(rb"([!#$%&'*+\-.^_`|~0-9A-Za-z]{1,100}):([\t\x20-\x7e\x80-\xff]*)")
"""The blanks around the value are taken away afterwards: a pattern that does it takes a second for a long line of them."""

_ONCE = frozenset(
    ("host", "origin", "content-length", "content-type", "transfer-encoding", "expect", "range")
)


class RefusedError(Exception):
    """This request is not answered: the HTTP status, and why. Nothing of what was sent is repeated."""

    def __init__(self, status: int, why: str) -> None:
        super().__init__(why)
        self.status = status


@dataclass(frozen=True)
class Head:
    """The head of a request. Header names are in lower case, in the order they came."""

    method: str
    target: str
    headers: tuple[tuple[str, str], ...]

    @property
    def path(self) -> str:
        """The target without what follows the question mark."""
        return self.target.partition("?")[0]

    def get(self, name: str) -> str | None:
        """The value of a header; None without it. One that came several times is None as well: nobody guesses."""
        values = [value for key, value in self.headers if key == name]
        return values[0] if len(values) == 1 else None


def read_request(raw: bytes) -> Head:
    """The head in `raw`, which is everything before the empty line. Raises RefusedError."""
    first, headers = _split(raw)
    if not (found := _REQUEST.fullmatch(first)):
        raise RefusedError(400, "this request cannot be read")
    target = found[2].decode("ascii")
    if len(target) > MOST_TARGET:
        raise RefusedError(414, "the address is too long")
    if _is_doubtful(target):
        raise RefusedError(400, "this address cannot be read")
    return Head(found[1].decode("ascii"), target, headers)


def read_answer(raw: bytes) -> tuple[int, tuple[tuple[str, str], ...]]:
    """Status and headers of an answer. Raises RefusedError."""
    first, headers = _split(raw)
    if not (found := _STATUS.fullmatch(first)):
        raise RefusedError(502, "this answer cannot be read")
    return int(found[1]), headers


def body_length(head: Head) -> int:
    """How many bytes follow the head of a request. Raises RefusedError unless that is certain."""
    length = head.get("content-length")
    has_encoding = any(name == "transfer-encoding" for name, _ in head.headers)
    if has_encoding:
        raise RefusedError(
            400 if length is not None else 411, "Content-Length alone must say how long the body is"
        )
    if length is None:
        if head.method == "POST":
            raise RefusedError(411, "Content-Length is missing")
        return 0
    if not re.fullmatch(r"[0-9]{1,12}", length):
        raise RefusedError(400, "Content-Length is not a number")
    if int(length) and head.method != "POST":
        raise RefusedError(400, "only a POST may have a body")
    return int(length)


def _split(raw: bytes) -> tuple[bytes, tuple[tuple[str, str], ...]]:
    lines = raw.split(b"\r\n")
    if len(lines) - 1 > MOST_HEADERS:
        raise RefusedError(431, "too many headers")
    headers = []
    for line in lines[1:]:
        if not (
            found := _HEADER.fullmatch(line)
        ):  # also a bare line feed, a folded line, a space before the colon
            raise RefusedError(400, "a header cannot be read")
        headers.append((found[1].decode("ascii").lower(), found[2].strip(b" \t").decode("latin-1")))
    names = [name for name, _ in headers]
    if any(names.count(name) > 1 for name in _ONCE.intersection(names)):
        raise RefusedError(400, "a header came twice")
    return lines[0], tuple(headers)


def _is_doubtful(target: str) -> bool:
    """Addresses that two programs could understand in two ways."""
    path = target.partition("?")[0]
    if "#" in target or "\\" in path or "//" in path or re.search(r"%(?![0-9A-Fa-f]{2})", path):
        return True
    decoded = unquote_to_bytes(path)
    parts = decoded.split(b"/")
    return (
        b"." in parts
        or b".." in parts
        or b"\\" in decoded
        or min(decoded) < 0x20
        or decoded.count(b"/") != path.count("/")
    )
