"""Carry one request to a service on this machine and its answer back, both as streams."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from front_door.head import MOST_HEAD_BYTES, Head, RefusedError, read_answer
from front_door.passing import MARK, NEEDS_LOGIN, Headers, answer_bytes, request_bytes
from front_door.settings import Service
from front_door.wire import PIECE, GoneError, Patience, Wire

log = logging.getLogger(__name__)


class SilentError(Exception):
    """The service gave no answer that can be passed on."""


class SessionEndedError(Exception):
    """The session ended while its answer was on the way: nothing more of it may go out."""

    def __init__(self, nothing_sent: bool) -> None:
        super().__init__("the session has ended")
        self.nothing_sent = nothing_sent


async def relay(
    head: Head,
    wire: Wire,
    service: Service,
    needs_login: tuple[str, ...],
    extra: Headers,
    may_go_on: Callable[[], bool],
) -> None:
    """Send the request on and the answer back.

    Raises SilentError as long as nothing was sent to the visitor, so that an error page can be; RefusedError for a
    visitor who sends too slowly; SessionEndedError; ConnectionError or TimeoutError when either side went away.
    """
    patience = wire.patience
    try:
        async with asyncio.timeout(patience.connect):
            reader, writer = await asyncio.open_connection("127.0.0.1", service.port, limit=MOST_HEAD_BYTES)
    except (OSError, TimeoutError) as error:
        raise SilentError(f"{service.name} does not listen on port {service.port}") from error
    try:
        if not may_go_on():
            raise SessionEndedError(nothing_sent=True)
        writer.write(request_bytes(head, service, needs_login))
        status, headers = await _send(wire, reader, writer, patience, may_go_on)
        length = _length(head, status, headers)
        asks = status == 403 and any(name == NEEDS_LOGIN for name, _ in headers)
        ends = (("Connection", "close"),) if wire.left else ()
        mine = (*extra, (MARK, "confirm" if asks else "in"), *ends)
        await wire.write(answer_bytes(status, headers, mine, length))
        if head.method != "HEAD" and status not in (204, 304):
            await _answer(reader, wire, length, patience, may_go_on)
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


async def _send(
    wire: Wire,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    patience: Patience,
    may_go_on: Callable[[], bool],
) -> tuple[int, Headers]:
    """Send the body while listening for the answer: a service may refuse before it has read everything."""

    async def send() -> None:
        async for piece in wire.pieces():
            writer.write(piece)
            async with asyncio.timeout(patience.write):
                await writer.drain()

    sending = asyncio.ensure_future(send())
    answering = asyncio.ensure_future(reader.readuntil(b"\r\n\r\n"))
    try:
        await _until_answered(sending, answering, patience, may_go_on)
        raw = await answering
        return read_answer(raw[:-4])
    except GoneError:
        raise
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, ConnectionError) as error:
        raise SilentError("the service gave no answer") from error
    except RefusedError as error:
        if error.status == 502:
            raise SilentError("the service gave an answer that cannot be read") from error
        raise
    finally:
        for task in (sending, answering):
            task.cancel()
        await asyncio.gather(sending, answering, return_exceptions=True)


async def _until_answered(
    sending: asyncio.Future[None],
    answering: asyncio.Future[bytes],
    patience: Patience,
    may_go_on: Callable[[], bool],
) -> None:
    """Wait for the head of the answer, and look from time to time whether the session still lasts."""
    clock = asyncio.get_running_loop().time
    sent_at = None
    waiting: set[asyncio.Future[Any]]
    while not answering.done():
        waiting = {answering} if sending.done() else {sending, answering}
        await asyncio.wait(waiting, timeout=patience.look, return_when=asyncio.FIRST_COMPLETED)
        if not may_go_on():
            raise SessionEndedError(nothing_sent=True)
        if sending.done():
            if isinstance(sending.exception(), RefusedError | GoneError):
                await sending  # the visitor is the one who failed
            sent_at = sent_at or clock()
            if clock() - sent_at > patience.answer:
                raise TimeoutError


def _length(head: Head, status: int, headers: Headers) -> int | None:
    """The length of the answer's body, None when it ends with the connection."""
    if any(name == "transfer-encoding" for name, _ in headers) or status < 200:
        raise SilentError("the service answered in a form that is not passed on")
    lengths = {value for name, value in headers if name == "content-length"}
    if not lengths:
        return 0 if head.method == "HEAD" else None
    length = lengths.pop()
    if lengths or not (length.isascii() and length.isdigit() and len(length) <= 12):
        raise SilentError("the service gave a length that cannot be read")
    return int(length)


async def _answer(
    reader: asyncio.StreamReader,
    wire: Wire,
    length: int | None,
    patience: Patience,
    may_go_on: Callable[[], bool],
) -> None:
    clock = asyncio.get_running_loop().time
    left, looked, heard = length, clock(), clock()
    while left != 0:
        try:
            async with asyncio.timeout(patience.look):
                piece = await reader.read(PIECE if left is None else min(PIECE, left))
        except TimeoutError:
            piece = None
        now = clock()
        if now - looked >= patience.look or piece is None:
            looked = now
            if not may_go_on():
                raise SessionEndedError(nothing_sent=False)
        if piece is None:
            if now - heard > patience.silence:
                raise TimeoutError("the service went silent")
            continue
        heard = now
        if not piece:
            if left is not None:
                raise ConnectionResetError("the service stopped in the middle")
            await wire.write(b"0\r\n\r\n")
            return
        if left is None:
            await wire.write(b"%x\r\n%s\r\n" % (len(piece), piece))
        else:
            left -= len(piece)
            await wire.write(piece)
