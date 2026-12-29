"""One connection: bytes with time limits. Slow senders and slow readers are cut off."""

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass

from front_door.head import Head, RefusedError, read_request

PIECE = 64 * 1024
ON_THE_WAY_TO_A_STRANGER = 4 * 1024
"""What Linux may hold for somebody who does not read (it takes the double). It counts as memory of the door, and stays
even after the door has ended the connection, until the other side reads or goes."""

ON_THE_WAY_TO_THE_OWNER = 256 * 1024
SMALL = 16 * 1024
"""More than any login needs; the largest is a new passkey."""


class GoneError(ConnectionError):
    """The visitor went away."""


@dataclass(frozen=True)
class Patience:
    """How many seconds the door waits, and for what."""

    idle: float = 300.0
    """for the next request on an open connection. The program in front must be the one who closes (cloudflared after
    60 s as we set it, Tailscale after 90, Caddy after 120): when the door does, a POST at that moment is lost"""
    head: float = 10.0
    """for a whole head, from its first byte"""
    piece: float = 15.0
    """for the next piece of a body"""
    small_body: float = 10.0
    """for the whole body of a login"""
    slowest_bytes_per_second: float = 4096.0
    """a large body may take a minute (four times `piece`), and a second more for each of these"""
    write: float = 60.0
    """for a reader to take a piece"""
    connect: float = 5.0
    answer: float = 100.0
    """for a service to begin its answer; Cloudflare gives up then as well"""
    silence: float = 600.0
    """between two pieces of an answer"""
    look: float = 5.0
    """between two looks whether the session still lasts, while an answer streams"""
    linger: float = 5.0
    """for a sender to notice that it was refused"""


class Wire:
    """A connection from the visitor's side."""

    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, patience: Patience
    ) -> None:
        self._reader, self._writer, self.patience = reader, writer, patience
        writer.transport.set_write_buffer_limits(high=0)  # `drain` waits until Linux has taken everything
        self.trust(False)
        self.left = 0
        """Bytes of the present body that have not been read."""
        self.wants_body = True
        """False for a HEAD: a body in its answer would be taken for the beginning of the next answer."""

        self.has_answered = False
        """Whether something was sent for the present request: then no other answer may follow."""
        self.is_last = False

    async def next_head(self) -> Head | None:
        """The next request; None when there is no other one. Raises RefusedError."""
        try:
            first = await asyncio.wait_for(self._reader.read(1), self.patience.idle)
        except (TimeoutError, ConnectionError):
            return None
        if not first:
            return None
        self.left, self.has_answered = 0, False
        try:
            async with asyncio.timeout(self.patience.head):
                rest = await self._reader.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError as error:
            raise RefusedError(431, "the head is too long") from error
        except TimeoutError as error:
            raise RefusedError(408, "the head did not arrive in time") from error
        except (asyncio.IncompleteReadError, ConnectionError):
            return None
        return read_request(first + rest[:-4])

    async def small_body(self, length: int) -> bytes:
        """A whole small body. Raises RefusedError."""
        try:
            async with asyncio.timeout(self.patience.small_body):
                body = await self._reader.readexactly(length)
        except TimeoutError as error:
            raise RefusedError(408, "the body did not arrive in time") from error
        except (asyncio.IncompleteReadError, ConnectionError) as error:
            raise GoneError from error
        self.left = 0
        return body

    async def pieces(self) -> AsyncIterator[bytes]:
        """The body, piece by piece. Raises RefusedError for a slow sender and GoneError for one who went away."""
        clock = asyncio.get_running_loop().time
        deadline = clock() + self.patience.piece * 4 + self.left / self.patience.slowest_bytes_per_second
        while self.left:
            try:
                async with asyncio.timeout(min(self.patience.piece, deadline - clock())):
                    piece = await self._reader.read(min(PIECE, self.left))
            except TimeoutError as error:
                raise RefusedError(408, "the body did not arrive in time") from error
            except ConnectionError as error:
                raise GoneError from error
            if not piece:
                raise GoneError
            self.left -= len(piece)
            yield piece

    def trust(self, is_owner: bool) -> None:
        """How much may be on the way: for the owner enough to be quick, for a stranger little."""
        size = ON_THE_WAY_TO_THE_OWNER if is_owner else ON_THE_WAY_TO_A_STRANGER
        with contextlib.suppress(OSError):  # the other side has gone already
            self._writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, size)

    async def write(self, data: bytes) -> None:
        """Send, piece by piece, and wait until Linux has taken it all. Nothing of it is copied before its turn. Raises
        ConnectionError or TimeoutError."""
        self.has_answered = True
        whole = memoryview(data)
        async with asyncio.timeout(self.patience.write):
            for start in range(0, len(whole), PIECE):
                self._writer.write(whole[start : start + PIECE])
                await self._writer.drain()

    async def close(self, linger: bool) -> None:
        """Close. With `linger`, keep reading for a moment: a sender in the middle of a body would otherwise lose the
        answer that says why it was refused."""
        with contextlib.suppress(ConnectionError, TimeoutError, OSError):
            if linger and not self._writer.is_closing():
                self._writer.write_eof()
                async with asyncio.timeout(self.patience.linger):
                    while await self._reader.read(PIECE):
                        pass
        self._writer.close()
        with contextlib.suppress(ConnectionError, TimeoutError, OSError):
            async with asyncio.timeout(self.patience.linger):
                await self._writer.wait_closed()
