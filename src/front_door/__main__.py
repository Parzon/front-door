"""Command line entry point.

    front-door serve                 answer until stopped
    front-door setup [--again]       print an address where the owner chooses the password
    front-door status                who is inside, who tried, who is blocked
    front-door blocked               the addresses that have to wait
    front-door unblock ADDRESS|all   let one in again; "all" also opens the password way again
    front-door log-out-all           end every session
    front-door rename https://NEW    another public name: the password stays, sessions and passkeys go
    front-door agent                 answers the voice: "did anybody try to get in?"

Exit codes: 0 all is well, 1 it did not work, 2 the command line is wrong.
"""

import argparse
import asyncio
import http.client
import json
import logging
import signal
import socket
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from front_door import __version__
from front_door.house import House
from front_door.place import PlaceError, only_one
from front_door.server import Door
from front_door.settings import DEFAULT_FILE, Settings, SettingsError, read_settings, write_origin
from front_door.store import StoreError, put_aside
from front_door.visitor import key_of
from front_door.words import State, spoken, status

LOOK_BACK_SECONDS = 7 * 24 * 3600


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="front-door", description="The login in front of a private web app."
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_FILE, help=f"the settings; default {DEFAULT_FILE}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="answer until stopped")
    setup = commands.add_parser("setup", help="print an address where the owner chooses the password")
    setup.add_argument("--again", action="store_true", help="replace everything, and end every session now")
    commands.add_parser("status", help="who is inside, who tried, who is blocked")
    commands.add_parser("blocked", help="the addresses that have to wait")
    commands.add_parser("unblock", help="let an address in again").add_argument("address", help='or "all"')
    commands.add_parser("log-out-all", help="end every session")
    commands.add_parser("rename", help="another public name").add_argument("origin", help="https://NEW")
    commands.add_parser("agent", help="answer the voice")
    return parser


def _state(house: House, now: float, answers: bool | None = None) -> State:
    return State(
        now,
        house.owner.is_set_up,
        house.passkeys.count(),
        house.sessions.all(now),
        house.tries.blocked(now),
        house.tries.closed_until(now),
        house.record.came(now - LOOK_BACK_SECONDS),
        house.record.tried(now - LOOK_BACK_SECONDS),
        answers,
    )


class _Connection(http.client.HTTPConnection):
    """To the door, wherever it answers."""

    def __init__(self, settings: Settings) -> None:
        super().__init__("127.0.0.1", settings.port, timeout=5)
        self._settings = settings

    def connect(self) -> None:
        if self._settings.port is not None:
            super().connect()
            return
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._settings.socket))


def _answers(settings: Settings) -> bool:
    """Whether the service answers a stranger in the way it should."""
    connection = _Connection(settings)
    try:
        connection.request("GET", "/", headers={"Host": settings.host, settings.visitor_header: "127.0.0.1"})
        answer = connection.getresponse()
        return answer.status == 401 and answer.getheader("X-Front-Door") == "login"
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


async def _serve(house: House) -> None:
    stop = asyncio.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(number, stop.set)
    door = Door(house)
    server = await door.listen()
    settings = house.settings
    place = settings.socket if settings.port is None else f"127.0.0.1:{settings.port}"
    logging.info("answering for %s on %s", settings.origin, place)
    await stop.wait()
    server.close()
    await door.stop()
    logging.info("stopped")


def _set_up(settings: Settings, again: bool, now: float) -> int:
    try:
        house = House(settings, now)
    except StoreError:
        if not again:
            raise
        try:
            with only_one(
                settings.data
            ):  # a door that runs keeps the old file open, and everybody in it inside
                put_aside(settings.data, str(int(now)))
                house = House(settings, now)
        except PlaceError as error:
            why = "The file is damaged, and the door that runs still uses it. Stop it first, then do this again:"
            raise PlaceError(f"{why}\n  systemctl --user stop front-door") from error
    try:
        if house.owner.is_set_up and not again:
            print(
                "There is a password already. To replace it and all keys, and to log every device out:",
                file=sys.stderr,
            )
            print("  front-door setup --again", file=sys.stderr)
            return 1
        code = house.begin_set_up(now)
    finally:
        house.close()
    print("Open this address on your phone within 30 minutes. It works once:")
    print(f"{settings.origin}/#set-up={code}")
    return 0


def _rename(file: Path, origin: str, now: float) -> int:
    write_origin(file, origin)
    House(read_settings(file), now).close()
    print(
        f"The door is now called {read_settings(file).origin}. The password stays, every device is logged out."
    )
    print("1. Restart the service: systemctl --user restart front-door")
    print("2. Bring the new name to the door (docs/moving.md)")
    print("3. Log in there with the password, and add Face ID again")
    return 0


def _agent(house: House, now: float) -> int:
    """The protocol of the orchestrator: one JSON object in, one out."""
    try:
        asked = json.loads(sys.stdin.read() or "{}")
        request = f"{asked.get('request') or ''} {asked.get('said') or ''}"
    except (ValueError, AttributeError):
        print("The request is not JSON.", file=sys.stderr)
        return 1
    reply, show = spoken(request, _state(house, now), house.settings.zone)
    print(json.dumps({"reply": reply, "show": show}))
    return 0


def _with_house(arguments: argparse.Namespace, house: House, now: float) -> int:
    code = 0
    if arguments.command == "serve":
        if not house.owner.is_set_up:
            logging.warning("there is no password yet: run front-door setup")
        with only_one(house.settings.data):
            asyncio.run(_serve(house))
    elif arguments.command == "status":
        answers = _answers(house.settings)
        print(status(_state(house, now, answers), house.settings.zone))
        code = 0 if answers and house.owner.is_set_up else 1
    elif arguments.command == "blocked":
        lines = status(_state(house, now), house.settings.zone).split("\n")
        print(
            "\n".join(one for one in lines if one.startswith(("Blocked", "Passwords")))
            or "Nobody is blocked."
        )
    elif arguments.command == "unblock":
        if arguments.address == "all":
            for one in house.tries.blocked(now):
                house.tries.unblock(one.address, now)
            house.tries.open_again()
            print("Nobody is blocked any more.")
        elif house.tries.unblock(key_of(arguments.address), now):
            print(f"{key_of(arguments.address)} may try again.")
        else:
            print(f"{key_of(arguments.address)} is not blocked.", file=sys.stderr)
            code = 1
    elif arguments.command == "log-out-all":
        with house.store.change():
            number = house.sessions.end_all()
            house.record.add("logged-out-everywhere", now, device="at the server")
        print(f"{number} logged out.")
    else:
        code = _agent(house, now)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the arguments, run the command, return the exit code."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("fido2").setLevel(logging.WARNING)
    arguments = _parser().parse_args(argv)
    now = time.time()
    try:
        if arguments.command == "rename":
            return _rename(arguments.config, arguments.origin, now)
        settings = read_settings(arguments.config)
        if arguments.command == "setup":
            return _set_up(settings, arguments.again, now)
        house = House(settings, now)
        try:
            return _with_house(arguments, house, now)
        finally:
            house.close()
    except (SettingsError, StoreError, PlaceError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
