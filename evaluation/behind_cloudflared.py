"""The real cloudflared in front of the door, without the internet: this program plays the edge of Cloudflare.

    docker run --rm --network none -u $(id -u):$(id -g) -e HOME=/tmp -v $PWD:$PWD -w $PWD \\
        -v /usr/local/bin/cloudflared:/usr/local/bin/cloudflared:ro nightshift-worker:2 \\
        .venv/bin/python evaluation/behind_cloudflared.py

It refuses to run where there is a network, so that cloudflared can reach nobody. Its tunnel, key and name are made up.
cloudflared dials the edge and is then the HTTP/2 server on that connection; curl is the client, through a pipe made
here. Needs curl. Exit code 1 when anything is not as it should be.
"""

import base64
import contextlib
import json
import os
import queue
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from door import HOST, ORIGIN, PASSWORD, Standin  # noqa: E402
from edge import Edge  # noqa: E402

TUNNEL = "00000000-0000-4000-8000-000000000001"
bad: list[str] = []


def tell(what: str, happened: object, good: bool) -> None:
    if not good:
        bad.append(what)
    print(f"{'ok ' if good else 'BAD'} {what}: {happened}", flush=True)


def pipe(one: socket.socket, other: socket.socket) -> None:
    with contextlib.suppress(OSError):
        while piece := one.recv(65536):
            other.sendall(piece)
    for end in (one, other):
        with contextlib.suppress(OSError):
            end.shutdown(socket.SHUT_RDWR)


class Cloudflare:
    """Takes the connections of cloudflared, and gives each to one curl that comes to `port`."""

    def __init__(self, work: Path) -> None:
        self.certificate = Edge(["h2.cftunnel.com"], 1, work)  # only for its certificate
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(work / "edge.pem")
        self._tunnels: queue.Queue[socket.socket] = queue.Queue()
        self._dialled, self._asked = (socket.create_server(("127.0.0.1", 0), backlog=50) for _ in range(2))
        self.edge_port, self.port = self._dialled.getsockname()[1], self._asked.getsockname()[1]
        threading.Thread(target=self._take, args=(context,), daemon=True).start()
        threading.Thread(target=self._give, daemon=True).start()

    def _take(self, context: ssl.SSLContext) -> None:
        while True:
            connection, _ = self._dialled.accept()
            with contextlib.suppress(OSError):
                self._tunnels.put(context.wrap_socket(connection, server_side=True))

    def _give(self) -> None:
        while True:
            visitor, _ = self._asked.accept()
            tunnel = self._tunnels.get(timeout=60)
            for ends in ((visitor, tunnel), (tunnel, visitor)):
                threading.Thread(target=pipe, args=ends, daemon=True).start()


class Again:
    """Starts cloudflared anew whenever it ends: it gives up when the edge closes before it was registered, and this
    edge cannot register anybody. So every request goes through a cloudflared of its own."""

    def __init__(self, call: list[str], log: Path) -> None:
        self._going = True
        self._process: subprocess.Popen[bytes] | None = None
        threading.Thread(target=self._run, args=(call, log), daemon=True).start()

    def _run(self, call: list[str], log: Path) -> None:
        while self._going:
            self._process = subprocess.Popen(call, stderr=log.open("a"))
            self._process.wait()

    def stop(self) -> None:
        self._going = False
        if self._process:
            self._process.send_signal(signal.SIGTERM)


def main() -> int:
    if [name for _, name in socket.if_nameindex() if name != "lo"]:
        print("There is a network here. Run it as the first lines of this file say.", file=sys.stderr)
        return 2
    work = Path(tempfile.mkdtemp())
    standin = Standin()
    config = work / "settings.toml"
    config.write_text(
        f'origin = "{ORIGIN}"\ndata = "{work}/data"\n[[service]]\nname = "voice"\npath = "/"\nport = {standin.port}\n'
    )
    (work / "tunnel.json").write_text(
        json.dumps(
            {"AccountTag": "0" * 32, "TunnelID": TUNNEL, "TunnelSecret": base64.b64encode(bytes(32)).decode()}
        )
    )
    text = (ROOT / "docs/deploy/tunnel.example.yml").read_text()
    text = text.replace("00000000-0000-0000-0000-000000000000", TUNNEL).replace(
        f"/home/YOU/.cloudflared/{TUNNEL}.json", str(work / "tunnel.json")
    )
    (work / "tunnel.yml").write_text(text.replace("/home/YOU/.local/share/front-door", str(work / "data")))
    edge = Cloudflare(work)
    program = [sys.executable, "-m", "front_door", "--config", str(config)]
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    def run(*words: str) -> str:
        return subprocess.run(
            [*program, *words], env=environment, capture_output=True, text=True, timeout=30
        ).stdout

    def start() -> subprocess.Popen[bytes]:
        running = subprocess.Popen([*program, "serve"], env=environment, stderr=(work / "door.log").open("a"))
        while "The door answers" not in run("status"):
            assert running.poll() is None
        return running

    def curl(path: str, *more: str, host: str = HOST) -> tuple[int, str]:
        address = [
            "--resolve",
            f"{host}:{edge.port}:127.0.0.1",
            "-H",
            f"Host: {host}",
            "-H",
            "CF-Connecting-IP: 203.0.113.7",
        ]
        call = [
            "curl",
            "-s",
            "--http2-prior-knowledge",
            "-m",
            "30",
            *address,
            "-w",
            "\n%{http_code}",
            *more,
            f"http://{host}:{edge.port}{path}",
        ]
        body, _, status = subprocess.run(
            call, capture_output=True, text=True, timeout=60, input="sound"
        ).stdout.rpartition("\n")
        return int(status or 0), body

    def post(path: str, *more: str) -> tuple[int, str]:
        return curl(path, "-H", f"Origin: {ORIGIN}", "-H", "Content-Type: application/json", *more)

    code = run("setup").rpartition("#set-up=")[2].strip()
    door = start()
    flags = [
        "--edge",
        f"127.0.0.1:{edge.edge_port}",
        "--protocol",
        "http2",
        "--cacert",
        str(work / "edge.pem"),
    ]
    call = ["cloudflared", "--no-autoupdate", "--config", str(work / "tunnel.yml"), "tunnel", *flags, "run"]
    tunnels = Again(call, work / "cloudflared.log")
    try:
        steps(curl, post, code, standin, work)
        door.kill()
        door.wait()
        status, body = curl("/")
        tell(
            "the door is killed: what a stranger reaches",
            status,
            status == 502 and "behind the door" not in body,
        )
        door = start()
        tell("the door is back", curl("/")[0], curl("/")[0] == 401)
    finally:
        tunnels.stop()
        door.terminate()
        log = (work / "cloudflared.log").read_text()
        if bad:
            print(log[-3000:])
    print(json.dumps({"bad": bad}))
    return 1 if bad else 0


def headers_in(file: Path) -> dict[str, str]:
    """The door's own headers, which cloudflared packs into one for the edge: name:value;name:value in base64."""
    lines = [line.partition(": ") for line in file.read_text().splitlines()]
    packed = next(value for name, _, value in lines if name.lower() == "cf-cloudflared-response-headers")
    pairs = [
        [base64.b64decode(part + "==").decode() for part in one.split(":")]
        for one in packed.strip().split(";")
    ]
    return {name.lower(): value for name, value in pairs}


def steps(curl, post, code: str, standin: Standin, work: Path) -> None:  # type: ignore[no-untyped-def]
    status, body = curl("/anything")
    tell("a stranger, through cloudflared and the socket", status, status == 401 and "password-form" in body)
    tell(
        "another name", curl("/", host="other.example.org")[0], curl("/", host="other.example.org")[0] == 404
    )
    value = json.dumps({"code": code, "password": PASSWORD})
    status, body = post("/front-door/set-up", "-d", value, "-D", str(work / "head"))
    given = headers_in(work / "head")
    cookie = given["set-cookie"].split(";")[0]
    tell(
        "the marks for the cache on the way",
        given.get("cloudflare-cdn-cache-control"),
        given.get("cloudflare-cdn-cache-control") == "no-store",
    )
    inside = ["-H", f"Cookie: {cookie}"]
    status, body = curl("/", *inside)
    tell("the owner after the set-up", (status, body), (status, body) == (200, "behind the door"))
    sound = work / "sound"
    sound.write_bytes(os.urandom(5_000_000))
    status, _ = post("/api/hear", *inside, "--data-binary", f"@{sound}")
    tell("5 MB of sound", status, status == 200 and standin.taken[-1].body == sound.read_bytes())
    before = len(standin.taken)
    status, _ = post("/api/hear", *inside, "-T", "-", "-X", "POST")
    tell(
        "a body without a length",
        f"{status}, {len(standin.taken) - before} arrived",
        len(standin.taken) == before,
    )
    status, _ = post("/api/hear", "--data-binary", f"@{sound}")
    tell("5 MB from somebody whose session is over", status, status == 401)

    plain = standin.answer

    def stream(connection: socket.socket, taken: object) -> None:
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
        for i in range(4):
            connection.sendall(f"data: {i}\n\n".encode())
            time.sleep(0.5)

    standin.answer = stream
    status, body = curl("/v1/x", *inside, "-w", "\n%{time_starttransfer} %{time_total}\n%{http_code}")
    events, _, times = body.rpartition("\n")
    first, last = map(float, times.split())
    tell(
        "four events in 2 seconds",
        f"begins after {first:.2f} s, ends after {last:.2f} s",
        events.count("data:") == 4 and last - first > 1.5,
    )
    standin.answer = plain
    got = [post("/front-door/login", "-d", '{"password": "wrong"}')[0] for _ in range(6)]
    tell("six wrong passwords", got, got == [401] * 5 + [429])


if __name__ == "__main__":
    sys.exit(main())
