"""The program as a process: set up, serve, end, kill, and the commands."""

import fcntl
import http.client
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest
from door import PASSWORD, Standin, read_all, request

ORIGIN = "https://agent.example.org"


@pytest.fixture
def program(tmp_path):
    standin = Standin()
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    config = tmp_path / "settings.toml"
    config.write_text(
        f'origin = "{ORIGIN}"\nport = {port}\ndata = "{tmp_path}/data"\n[[service]]\nname = "voice"\npath = "/"\nport = {standin.port}\n'
    )
    yield Program(config, port)
    standin.close()


class Program:
    def __init__(self, config, port):
        self.config, self.port, self.running = config, port, None

    def command(self, *words, given=""):
        call = [sys.executable, "-m", "front_door", "--config", str(self.config), *words]
        return subprocess.run(
            call,
            capture_output=True,
            text=True,
            input=given,
            env={**os.environ, "PYTHONPATH": "src"},
            timeout=60,
        )

    def start(self):
        call = [sys.executable, "-m", "front_door", "--config", str(self.config), "serve"]
        self.running = subprocess.Popen(
            call, env={**os.environ, "PYTHONPATH": "src"}, stderr=subprocess.PIPE, text=True
        )
        while self.command("status").stdout.find("The door answers") < 0:
            assert self.running.poll() is None

    def end(self, number=signal.SIGTERM):
        self.running.send_signal(number)
        code = self.running.wait(10)
        return code, self.running.stderr.read()

    def ask(self, method, path, value=None, cookie="", origin=ORIGIN):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {
            "Host": origin.removeprefix("https://"),
            "CF-Connecting-IP": "203.0.113.7",
            "Cookie": cookie,
        }
        if method == "POST":
            headers |= {"Origin": origin, "Content-Type": "application/json"}
        connection.request(method, path, json.dumps(value) if method == "POST" else None, headers)
        answer = connection.getresponse()
        answer.read()
        return answer.status, (answer.getheader("Set-Cookie") or "").partition(";")[0]


def test_from_the_set_up_to_a_kill_and_a_new_name(program):
    first = program.command("setup")
    code = re.search(rf"^{ORIGIN}/#set-up=(\S+)$", first.stdout, re.M)[1]
    program.start()
    status, cookie = program.ask("POST", "/front-door/set-up", {"code": code, "password": PASSWORD})
    assert status == 200 and program.ask("GET", "/", cookie=cookie)[0] == 200
    for _ in range(5):
        assert program.ask("POST", "/front-door/login", {"password": "a wrong one"})[0] == 401

    program.end(signal.SIGKILL)
    program.start()
    assert program.ask("GET", "/", cookie=cookie)[0] == 200, "a session outlives a crash"
    assert program.ask("POST", "/front-door/login", {"password": PASSWORD})[0] == 429, "and so does a block"
    assert "203.0.113.7" in program.command("blocked").stdout
    assert program.command("unblock", "203.0.113.7").returncode == 0
    assert program.command("unblock", "203.0.113.7").returncode == 1
    assert program.command("blocked").stdout == "Nobody is blocked.\n"

    status = program.command("status")
    assert (
        status.returncode == 0 and "1 device logged in" in status.stdout and "5 wrong tries" in status.stdout
    )
    said = json.loads(program.command("agent", given='{"request": "did anybody try to get in"}').stdout)
    assert "5 wrong tries from 1 address" in said["reply"] and "\n" not in said["reply"]

    refused = program.command("setup")
    assert refused.returncode == 1 and "--again" in refused.stderr

    began = time.monotonic()
    code, log = program.end()
    assert code == 0 and time.monotonic() - began < 5
    for secret in (PASSWORD, "a wrong one", cookie.partition("=")[2]):
        assert secret not in log

    renamed = program.command("rename", "https://new.example.net")
    assert renamed.returncode == 0 and "restart" in renamed.stdout
    program.start()
    assert program.ask("GET", "/", cookie=cookie, origin="https://new.example.net")[0] == 401
    assert program.ask("GET", "/", cookie=cookie)[0] == 403, "the old name is not answered"
    assert (
        program.ask("POST", "/front-door/login", {"password": PASSWORD}, origin="https://new.example.net")[0]
        == 200
    )
    assert program.command("log-out-all").stdout == "1 logged out.\n"
    program.end()


@pytest.fixture
def on_socket(program, tmp_path):
    """The same program without a port in its settings."""
    text = program.config.read_text()
    program.config.write_text(re.sub(r"(?m)^port = .*\n", "", text, count=1))
    program.socket = tmp_path / "data" / "door.sock"
    yield program
    if program.running and program.running.poll() is None:
        program.running.kill()


def listening_ports(process):
    """The TCP ports on which a process listens, from what Linux says about it."""
    links = [os.readlink(one) for one in Path(f"/proc/{process.pid}/fd").iterdir() if one.is_symlink()]
    held = {link[8:-1] for link in links if link.startswith("socket:[")}
    rows = [
        line.split()
        for name in ("tcp", "tcp6")
        for line in Path(f"/proc/net/{name}").read_text().splitlines()[1:]
    ]
    return [row[1] for row in rows if row[3] == "0A" and row[9] in held]


def test_on_its_socket_the_door_takes_no_port_and_shares_with_nobody(on_socket):
    on_socket.command("setup")
    on_socket.start()
    assert listening_ports(on_socket.running) == []
    assert (
        on_socket.socket.stat().st_mode & 0o777 == 0o600
        and on_socket.socket.parent.stat().st_mode & 0o777 == 0o700
    )


def test_behind_tailscale_on_the_socket_the_right_name_opens_and_others_do_not(on_socket):
    """Requests as Tailscale 1.104 sends them to a socket: Host is localhost, the rest it writes itself."""
    on_socket.config.write_text('visitor_header = "x-forwarded-for"\n' + on_socket.config.read_text())
    on_socket.command("setup")
    on_socket.start()

    def ask(**headers):
        connection = http.client.HTTPConnection("localhost")
        connection.sock = socket.socket(socket.AF_UNIX)
        connection.sock.connect(str(on_socket.socket))
        connection.request(
            "GET", "/", headers={name.replace("_", "-"): value for name, value in headers.items()}
        )
        return connection.getresponse().status

    real = {"Host": "localhost", "X_Forwarded_For": "203.0.113.7", "X_Forwarded_Proto": "https"}
    assert ask(**real, X_Forwarded_Host="agent.example.org") == 401
    assert ask(**real, X_Forwarded_Host="evil.example") == 403
    assert ask(**real) == 403
    assert ask(Host="localhost", X_Forwarded_Host="agent.example.org") == 400, "nobody without an address"


def test_a_burst_of_visitors_is_not_turned_away(on_socket):
    """While the door is busy for a moment, Linux keeps the new ones for it."""
    on_socket.command("setup")
    on_socket.start()
    on_socket.running.send_signal(signal.SIGSTOP)
    waiting = []
    try:
        for _ in range(800):
            one = socket.socket(socket.AF_UNIX)
            one.setblocking(False)
            one.connect(str(on_socket.socket))
            waiting.append(one)
    finally:
        on_socket.running.send_signal(signal.SIGCONT)
        for one in waiting:
            one.close()
    assert "The door answers" in on_socket.command("status").stdout


def test_a_new_set_up_says_so_when_it_cannot_shut_the_running_door(on_socket, tmp_path):
    """The file is damaged, but the door still has the old one open: whoever is inside would stay inside."""
    on_socket.command("setup")
    on_socket.start()
    file = tmp_path / "data" / "door.sqlite3"
    copy = tmp_path / "damaged"
    copy.write_bytes(b"broken" * 1000)
    copy.replace(file)
    refused = on_socket.command("setup", "--again")
    assert (
        refused.returncode == 1 and "stop front-door" in refused.stderr and "#set-up=" not in refused.stdout
    )
    assert not list((tmp_path / "data").glob("door.damaged-*"))
    on_socket.end()
    assert "#set-up=" in on_socket.command("setup", "--again").stdout


def test_a_second_door_does_not_take_the_place_of_the_first(on_socket):
    on_socket.command("setup")
    on_socket.start()
    second = on_socket.command("serve")
    assert second.returncode == 1 and "runs already" in second.stderr
    assert "The door answers" in on_socket.command("status").stdout


def test_a_killed_door_comes_back_and_nobody_answers_meanwhile(on_socket):
    on_socket.command("setup")
    on_socket.start()
    on_socket.end(signal.SIGKILL)
    assert on_socket.socket.exists(), "a kill leaves the socket behind"
    assert "DOES NOT ANSWER" in on_socket.command("status").stdout
    on_socket.start()
    assert "The door answers" in on_socket.command("status").stdout


def test_something_else_in_the_place_is_left_alone(on_socket):
    on_socket.command("setup")
    on_socket.socket.write_text("mine")
    failed = on_socket.command("serve")
    assert (
        failed.returncode == 1 and "not a socket" in failed.stderr and on_socket.socket.read_text() == "mine"
    )


def test_a_damaged_file_stops_the_service_and_a_new_set_up_repairs_it(program, tmp_path):
    program.command("setup")
    (tmp_path / "data" / "door.sqlite3").write_bytes(b"broken" * 1000)
    failed = program.command("serve")
    assert (
        failed.returncode == 1 and "Nobody can log in" in failed.stderr and "Traceback" not in failed.stderr
    )
    assert program.command("setup").returncode == 1
    assert "#set-up=" in program.command("setup", "--again").stdout
    assert len(list((tmp_path / "data").glob("door.damaged-*.sqlite3"))) == 1


def test_wrong_words_and_wrong_settings(program, tmp_path):
    assert program.command().returncode == 2
    assert program.command("unblock", "somebody").returncode == 1
    assert program.command("agent", given="nonsense").returncode == 1
    program.config.write_text("nonsense")
    failed = program.command("status")
    assert failed.returncode == 1 and "TOML" in failed.stderr


def test_who_reads_nothing_gets_little(on_socket):
    """What lies unread counts as memory of the door. More is sent only as it is read, and then all of it."""
    on_socket.command("setup")
    on_socket.start()
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(10)
        line.connect(str(on_socket.socket))
        line.sendall(
            request("GET", "/icons/icon-512.png", close=False) * 9 + request("GET", "/icons/icon-512.png")
        )
        time.sleep(0.5)
        unread = struct.unpack("i", fcntl.ioctl(line, termios.FIONREAD, bytes(4)))[0]
        assert 0 < unread < 20_000
        raw = read_all(line)
    assert raw.count(b"HTTP/1.1 200 OK") == 10
