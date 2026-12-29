"""The program as a process: set up, serve, end, kill, and the commands."""

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

import pytest
from door import PASSWORD, Standin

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
