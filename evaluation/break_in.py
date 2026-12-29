"""Try to break in: only ever into a door that this program has started itself, on 127.0.0.1.

    uv run python evaluation/break_in.py --work A-NEW-FOLDER [--rounds 20000]

Prints one line for each attempt: what was tried, and what happened. Exit code 1 when anything got through.
"""

import argparse
import copy
import json
import logging
import random
import resource
import socket
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from authenticator import Phone  # noqa: E402
from door import HOST, ORIGIN, PASSWORD, Running, Standin, parse, plain, read_all, request  # noqa: E402

from front_door.wire import Patience  # noqa: E402

SET_UP: dict[str, str] = {}
failed: list[str] = []
errors: list[str] = []


class Listen(logging.Handler):
    """An unexpected error in the door counts as a hole."""

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.ERROR:
            errors.append(record.getMessage())


def tell(what: str, happened: object, good: bool) -> None:
    if not good:
        failed.append(what)
    print(f"{'ok  ' if good else 'HOLE'} {what}: {happened}", flush=True)


def mutate(raw: bytes, chance: random.Random) -> bytes:
    """A request with one to four small changes of the kind that parsers disagree about."""
    bits = [b"\r", b"\n", b"\r\n", b"\0", b" ", b"\t", b":", b",", b";", b"\x0b", b"\x85", b"\xa0", b"0", b"-", b"+", b"chunked", b"Content-Length: 3\r\n",
            b"Transfer-Encoding: chunked\r\n", b"Host: x\r\n", b"%2e%2e/", b"/../", b"HTTP/1.0", b"\r\n\r\n", b"Cookie: a=b\r\n", b"\xff"]  # fmt: skip
    data = bytearray(raw)
    for _ in range(chance.randint(1, 4)):
        at = chance.randrange(len(data))
        kind = chance.random()
        if kind < 0.6:
            data[at:at] = chance.choice(bits)
        elif kind < 0.8:
            del data[at : at + chance.randint(1, 8)]
        else:
            data[at] = chance.randrange(256)
    return bytes(data)


def broken_heads(door: Running, standin: Standin, cookie: str, rounds: int) -> None:
    """Without a session nothing may arrive behind the door; with one, only what was asked, once."""
    chance = random.Random(1)
    statuses: Counter[int] = Counter()

    def one(raw: bytes) -> None:
        with socket.create_connection(("127.0.0.1", door.port), timeout=30) as connection:
            connection.sendall(raw)
            connection.shutdown(socket.SHUT_WR)
            answer = read_all(connection)
        statuses[parse(answer).status if answer else 0] += 1

    base = [
        request("GET", "/", address="198.51.100.{}"),
        request("POST", "/api/say", b"abc"),
        request("POST", "/front-door/devices", b"{}"),
    ]
    standin.taken.clear()
    jobs = [mutate(chance.choice(base).replace(b"{}", str(i % 250).encode()), chance) for i in range(rounds)]
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(one, jobs))
    tell(
        f"{rounds} broken requests without a session",
        f"{dict(statuses)}, {len(standin.taken)} arrived behind",
        not standin.taken and not statuses[500] and not statuses[200],
    )

    statuses.clear()
    inside = request(
        "POST", "/api/say", b"GET /smuggled HTTP/1.1\r\nHost: a\r\n\r\n", {"Cookie": cookie}, close=False
    )
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(one, [mutate(inside, chance) for _ in range(rounds)]))
    strange = [
        taken
        for taken in standin.taken
        if "smuggled" in taken.first
        or "transfer-encoding" in taken.headers
        or taken.headers.get("host") != f"127.0.0.1:{standin.port}"
    ]
    tell(
        f"{rounds} broken requests with a session, a second one hidden in the body",
        f"{dict(statuses)}, {len(standin.taken)} arrived, {len(strange)} strange",
        not strange and not statuses[500],
    )


def broken_keys(door: Running, cookie: str, rounds: int) -> None:
    phone = Phone(ORIGIN, HOST)
    door.post("passkey/add", phone.create(door.post("passkey/offer", {}, cookie).json), cookie)
    chance = random.Random(2)
    statuses: Counter[int] = Counter()
    for i in range(rounds):
        answer = copy.deepcopy(
            phone.get(door.post("passkey/question", {}, address=f"198.18.{i // 250}.{i % 250}").json)
        )
        part = chance.choice(["clientDataJSON", "authenticatorData", "signature", "rawId"])
        place = answer if part == "rawId" else answer["response"]
        text = list(place[part])
        at = chance.randrange(len(text) - 2)  # the last character may carry bits that mean nothing
        text[at] = chance.choice([c for c in "ABab01-_%=\n" if c != text[at]])
        place[part] = (
            "".join(text) if chance.random() < 0.8 else chance.choice([None, 1, [], {}, "", "é", "A" * 9000])
        )
        statuses[door.post("passkey/login", answer, address=f"198.18.{i // 250}.{i % 250}").status] += 1
    tell(f"{rounds} passkey answers with one false character", dict(statuses), set(statuses) <= {401})
    before = phone.get(door.post("passkey/question", {}, address="198.18.201.1").json)
    with ThreadPoolExecutor(20) as pool:
        got = Counter(
            pool.map(
                lambda i: door.post("passkey/login", before, address=f"198.18.200.{i}").status, range(20)
            )
        )
    tell("the same right answer 20 times at once", dict(got), got[200] == 1)


def the_set_up_code(door: Running) -> tuple[str, str]:
    house = door.house()
    code = house.begin_set_up(door.clock())
    house.close()
    with ThreadPoolExecutor(10) as pool:
        got = list(
            pool.map(lambda i: door.post("set-up", {"code": code, "password": f"{PASSWORD} {i}"}), range(10))
        )
    tell(
        "the same set-up code 10 times at once",
        dict(Counter(one.status for one in got)),
        sum(one.status == 200 for one in got) == 1,
    )
    return next((one.cookie, f"{PASSWORD} {i}") for i, one in enumerate(got) if one.status == 200)


def guessing(door: Running, cookie: str) -> None:
    """Many addresses at once: how many guesses does an attacker get, and what does the owner notice meanwhile? Each
    guess that is looked at takes a third of a second of one processor, one after the other."""
    phone = Phone(ORIGIN, HOST)
    door.post("login", {"password": SET_UP["password"]}, cookie, address="203.0.113.98")
    added = door.post("passkey/add", phone.create(door.post("passkey/offer", {}, cookie).json), cookie)
    longest: list[float] = []

    def guess(i: int) -> int:
        began = time.monotonic()
        status = door.post("login", {"password": f"guess {i}"}, address=f"198.51.{i // 250}.{i % 250}").status
        longest.append(time.monotonic() - began)
        return status

    with ThreadPoolExecutor(32) as pool:
        jobs = [pool.submit(guess, i) for i in range(500)]
        faces, statuses = [], [added.status]
        while not all(job.done() for job in jobs) and len(faces) < 15:
            began = time.monotonic()
            question = door.post("passkey/question", {}, address="203.0.113.98").json
            statuses.append(door.post("passkey/login", phone.get(question), address="203.0.113.98").status)
            faces.append(time.monotonic() - began)
        got = Counter(job.result() for job in jobs)
    inside = door.ask("GET", "/", headers={"Cookie": cookie}).status
    tell(
        "500 guesses from 500 addresses",
        f"{got[401]} were looked at, the last after {max(longest):.0f} s; the owner's session answers {inside}",
        got[401] == 30 and inside == 200,
    )
    tell(
        "logging in with a passkey meanwhile",
        f"{len(faces)} times, {max(faces) * 1000:.0f} ms at most, {set(statuses)}",
        set(statuses) == {200} and max(faces) < 2,
    )


def slow_ones(door: Running, cookie: str) -> None:
    """Slow heads, slow bodies, and readers that do not read, while the owner goes on."""
    held = []
    for i in range(2000):
        one = socket.create_connection(("127.0.0.1", door.port))
        address = f"198.18.{i // 250}.{i % 250}"
        kind = i % 3
        whole = request("POST", "/front-door/login", b"{}", {"Content-Length": "2000"}, address)
        one.sendall(
            whole[:40]
            if kind == 0
            else whole
            if kind == 1
            else request("POST", "/api/hear", b"x", {"Content-Length": "9000000"}, address)
        )
        held.append(one)
    times = []
    for _ in range(50):
        began = time.monotonic()
        assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 200
        times.append(time.monotonic() - began)
    tell(
        "2000 slow senders at once",
        f"the owner waits {sorted(times)[25] * 1000:.1f} ms, at most {max(times) * 1000:.1f} ms",
        max(times) < 1,
    )
    time.sleep(12)
    closed = 0
    for one in held:
        one.settimeout(0.2)
        try:
            while one.recv(65536):
                pass
            closed += 1
        except TimeoutError:
            pass
        except OSError:
            closed += 1
        one.close()
    tell("are they cut off after 12 seconds", f"{closed} of 2000", closed == 2000)


def writes_by_strangers(door: Running, cookie: str, rounds: int) -> None:
    """False set-up codes and keys from everywhere: each could cost a write to the disk."""
    going = True

    def flood_them(part: int) -> int:
        i = 0
        while going:
            name, i = ("set-up", "passkey/login")[i % 2], i + 1
            door.post(name, {"code": "x"}, address=f"2001:db8:{part:x}:{i:x}::1")
        return i

    with ThreadPoolExecutor(8) as pool:
        parts = [pool.submit(flood_them, part) for part in range(8)]
        times, statuses = [], set()
        for _ in range(rounds // 40):
            began = time.monotonic()
            statuses.add(door.ask("GET", "/", headers={"Cookie": cookie}).status)
            times.append(time.monotonic() - began)
        going = False
        count = sum(part.result() for part in parts)
    times.sort()
    tell(
        f"{count} false codes and keys while the owner works",
        f"the owner waits {times[len(times) // 2] * 1000:.1f} ms, at most {times[-1] * 1000:.1f} ms",
        times[-1] < 1 and statuses == {200},
    )


def cache_tricks(door: Running, standin: Standin, cookie: str) -> None:
    """Private answers under names that look like files, which a cache on the way likes to keep."""
    standin.answer = plain(b"private", "Cache-Control: public, max-age=9999")
    kept = []
    for path in (
        "/api/news/a.css",
        "/a.js?x=.png",
        "/api/news;a.css",
        "/api/news%0a.css",
        "/icons/icon-192.png/x",
    ):
        got = door.ask("GET", path, headers={"Cookie": cookie})
        if got.status == 200 and (
            "private" not in (got.get("cache-control") or "")
            or got.get("cloudflare-cdn-cache-control") != "no-store"
        ):
            kept.append(path)
    tell("private answers under the names of files", f"{len(kept)} may be cached on the way", not kept)


def strange_first_bytes(door: Running) -> None:
    got = Counter()
    for raw in (
        b"\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03" + b"\0" * 100 + b"\r\n\r\n",
        b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n",
        b"GET /\r\n\r\n",
        b"\r\n\r\n",
        b"\0" * 40000,
    ):
        answer = door.raw(raw, seconds=40)
        got[parse(answer).status if answer else 0] += 1
    tell("TLS, HTTP/2, HTTP/0.9 and zeros at the plain port", dict(got), set(got) <= {0, 400, 408, 431})


def flood(door: Running, rounds: int) -> None:
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    began = time.monotonic()
    with ThreadPoolExecutor(16) as pool:
        got = Counter(
            pool.map(lambda i: door.ask("GET", "/", address=f"2001:db8:{i:x}::1").status, range(rounds))
        )
    grown = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) // 1024
    tell(
        f"{rounds} strangers, each from another network",
        f"{dict(got)}, {rounds / (time.monotonic() - began):.0f} a second, {grown} MB more memory",
        grown < 100,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=20000)
    arguments = parser.parse_args()
    logging.getLogger().addHandler(Listen())
    standin = Standin()
    door = Running(arguments.work / str(time.time_ns()), standin.port, patience=Patience(), clock=time.time)
    try:
        cookie, password = the_set_up_code(door)
        SET_UP["password"] = password
        strange_first_bytes(door)
        broken_heads(door, standin, cookie, arguments.rounds)
        broken_keys(door, cookie, arguments.rounds // 20)
        cookie = door.post("login", {"password": password}, address="203.0.113.99").cookie  # a new allowance
        writes_by_strangers(door, cookie, arguments.rounds)
        cache_tricks(door, standin, cookie)
        flood(door, arguments.rounds)
        guessing(door, cookie)
        slow_ones(door, cookie)
        tell("unexpected errors inside the door", errors[:3] or "none", not errors)
        tell("threads left hanging", threading.active_count(), threading.active_count() < 40)
    finally:
        door.close()
        standin.close()
    print(json.dumps({"holes": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
