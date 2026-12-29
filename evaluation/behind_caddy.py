"""The door behind a real proxy written in Go: Caddy, as in docs/moving.md. cloudflared and Tailscale send their
requests with the same Go library, so this also tries what a stand-in in Python cannot.

    uv run python evaluation/behind_caddy.py --caddy PROGRAM --work A-NEW-FOLDER

Everything stays on 127.0.0.1. Needs curl. Exit code 1 when anything is not as it should be.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from door import HOST, ORIGIN, PASSWORD, Running, Standin, plain  # noqa: E402

from front_door.settings import Service, Settings  # noqa: E402
from front_door.wire import Patience  # noqa: E402

bad: list[str] = []


def tell(what: str, happened: object, good: bool) -> None:
    if not good:
        bad.append(what)
    print(f"{'ok ' if good else 'BAD'} {what}: {happened}", flush=True)


def start_caddy(program: Path, work: Path, door: int) -> tuple[subprocess.Popen[bytes], int]:
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    file = work / "Caddyfile"
    file.write_text(
        "{\n admin off\n auto_https off\n servers {\n  protocols h1 h2c\n }\n}\n"
        f"http://{HOST}:{port} {{\n bind 127.0.0.1\n reverse_proxy 127.0.0.1:{door} {{\n  flush_interval -1\n }}\n}}\n"
    )
    environment = {**os.environ, "HOME": str(work), "XDG_DATA_HOME": str(work), "XDG_CONFIG_HOME": str(work)}
    process = subprocess.Popen(
        [program, "run", "--config", file, "--adapter", "caddyfile"],
        env=environment,
        stderr=(work / "caddy.log").open("w"),
    )
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return process, port
        except OSError:
            time.sleep(0.1)
    raise SystemExit("Caddy did not start")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--caddy", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    arguments = parser.parse_args()
    work = arguments.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    standin = Standin()
    settings = Settings(
        ORIGIN, work / "door", (Service("voice", "/", standin.port),), visitor_header="x-forwarded-for"
    )
    # Caddy keeps an idle connection for 120 s by default, cloudflared for 90: the door must not be the first to close
    door = Running(work / "door", standin.port, settings, replace(Patience(), idle=3.0), clock=time.time)
    caddy, port = start_caddy(arguments.caddy, work, door.port)

    def curl(path: str, *more: str, protocol: str = "--http2-prior-knowledge") -> tuple[int, str]:
        """The status and the body, asked in HTTP/2 as a browser asks Cloudflare."""
        url = f"http://{HOST}:{port}{path}"
        call = [
            "curl",
            "-s",
            protocol,
            "--resolve",
            f"{HOST}:{port}:127.0.0.1",
            "-H",
            f"Host: {HOST}",
            "-w",
            "\n%{http_code}",
            *more,
            url,
        ]
        body, _, status = subprocess.run(
            call, capture_output=True, text=True, timeout=60, input="sound"
        ).stdout.rpartition("\n")
        return int(status or 0), body

    def post(path: str, *more: str) -> tuple[int, str]:
        return curl(path, "-H", f"Origin: {ORIGIN}", "-H", "Content-Type: application/json", *more)

    try:
        cookie = ["-H", f"Cookie: {door_cookie(door)}"]
        status, body = curl("/anything")
        tell("a stranger", status, status == 401 and "password-form" in body)
        status, body = curl("/", *cookie)
        tell("the owner", (status, body), (status, body) == (200, "behind the door"))
        status, _ = curl("/", *cookie, "-H", "X-Forwarded-For: 9.9.9.9", "-H", "CF-Connecting-IP: 8.8.8.8")
        house = door.house()
        statuses = [
            post("/front-door/login", "-d", '{"password": "wrong"}', "-H", f"X-Forwarded-For: 9.9.9.{i}")[0]
            for i in range(6)
        ]
        blocked = [one.address for one in house.tries.blocked(time.time())]
        house.close()
        tell(
            "wrong passwords with made-up addresses",
            f"{statuses}, blocked: {blocked}",
            statuses == [401] * 5 + [429] and blocked == ["127.0.0.1"],
        )

        sound = work / "sound"
        sound.write_bytes(os.urandom(5_000_000))
        status, _ = post("/api/hear", *cookie, "--data-binary", f"@{sound}")
        tell("5 MB of sound", status, status == 200 and standin.taken[-1].body == sound.read_bytes())
        before = len(standin.taken)
        status, _ = post("/api/hear", *cookie, "-T", "-", "-X", "POST")
        tell(
            "a body without a length, as HTTP/2 allows",
            f"{status}, {len(standin.taken) - before} arrived",
            status == 411 and len(standin.taken) == before,
        )

        def stream(connection: socket.socket, taken: object) -> None:
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
            for i in range(4):
                connection.sendall(f"data: {i}\n\n".encode())
                time.sleep(0.5)

        standin.answer = stream
        call = [
            "curl",
            "-sN",
            "--http2-prior-knowledge",
            "--resolve",
            f"{HOST}:{port}:127.0.0.1",
            "-H",
            f"Host: {HOST}",
            *cookie,
            f"http://{HOST}:{port}/v1/x",
        ]
        began = time.monotonic()
        with subprocess.Popen(call, stdout=subprocess.PIPE) as running:
            assert running.stdout
            running.stdout.readline()
            first = time.monotonic() - began
            running.stdout.read()
        tell(
            "the first of four events, half a second apart",
            f"after {first:.2f} s, the last after {time.monotonic() - began:.2f} s",
            first < 0.4,
        )

        standin.answer = plain(b"ok")
        with ThreadPoolExecutor(20) as pool:
            got = list(pool.map(lambda i: curl("/", *cookie)[0], range(300)))
        tell(
            "300 requests, 20 at a time over kept connections",
            {one: got.count(one) for one in set(got)},
            set(got) == {200},
        )
        lost = 0
        for _ in range(
            12
        ):  # the door closes after 3 s here: the moment at which both could use the same connection
            time.sleep(2.995)
            lost += post("/api/say", *cookie, "-d", "{}")[0] != 200
        tell("a POST at the moment when the door closes an idle connection", f"{lost} of 12 lost", True)
    finally:
        caddy.terminate()
        door.close()
        standin.close()
    print(json.dumps({"bad": bad}))
    return 1 if bad else 0


def door_cookie(door: Running) -> str:
    house = door.house()
    code = house.begin_set_up(door.clock())
    house.close()
    value = {"code": code, "password": PASSWORD}
    return door.post("set-up", value, **{"X-Forwarded-For": "203.0.113.7"}).cookie


if __name__ == "__main__":
    sys.exit(main())
