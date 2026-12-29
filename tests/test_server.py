"""What passes, what does not, and in which form. Requests are written byte by byte, as somebody hostile would."""

import json
import os
import socket
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from door import HOST, PASSWORD, Running, parse, plain, read_all, request

from front_door.pages import OPEN
from front_door.passing import private
from front_door.settings import Service, Settings
from front_door.wire import Patience

HIDDEN = ("/", "/index.html", "/app.js", "/sw.js", "/health", "/api/news?after=1", "/api/agents", "/v1/models", "/panel/", "/robots.txt",
          "/favicon.ico", "/front-door/", "/front-door/devices.js", "/front-door/nothing", "/.env", "/icons/", "/ICONS/icon-180.png")  # fmt: skip


@pytest.fixture
def cookie(door):
    return {"Cookie": door.set_up()}


@pytest.mark.parametrize("path", HIDDEN)
def test_a_stranger_learns_nothing(door, standin, path):
    door.set_up()
    for method in ("GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH", "TRACE", "PROPFIND"):
        got = door.ask(method, path, b"" if method == "POST" else None)
        assert got.status == 401, (method, path)
        assert got.get("x-robots-tag").startswith("noindex") and got.get("cache-control").startswith(
            "no-store"
        )
    assert standin.taken == []


def test_there_or_not_is_the_same_for_a_stranger(door):
    pages = {
        (got.body, tuple(got.headers))
        for path in ("/", "/app.js", "/panel/", "/nothing")
        for got in [door.ask("GET", path)]
    }
    assert len(pages) == 1
    calls = {
        (got.body, tuple(got.headers))
        for path in ("/api/agents", "/api/nothing", "/health", "/panel/api/state", "/feed/api/x")
        for got in [door.ask("GET", path)]
    }
    assert len(calls) == 1


@pytest.mark.parametrize(
    "cookie",
    ["__Host-front-door=", "__Host-front-door=x", "__Host-front-door=" + "a" * 5000, "front-door=x", "=;;=", "__Host-front-door=a; __Host-front-door=b"],
)  # fmt: skip
def test_a_made_up_cookie_opens_nothing(door, cookie):
    door.set_up()
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 401


def test_the_open_files_are_the_doors_own(door, standin):
    for path in OPEN:
        got = door.ask("GET", path)
        assert got.status == 200 and got.body, path
        assert door.ask("HEAD", path).get("content-length") == str(len(got.body))
    assert json.loads(door.ask("GET", "/app.webmanifest").body)["scope"] == "/"
    assert standin.taken == []


def test_the_login_page_carries_a_strict_policy(door):
    got = door.ask("GET", "/anything")
    policy = got.get("content-security-policy")
    assert "default-src 'none'" in policy and "unsafe" not in policy and "frame-ancestors 'none'" in policy
    assert got.get("strict-transport-security") and got.get("x-content-type-options") == "nosniff"
    text = got.body.decode()
    assert "<script>" not in text and " style=" not in text and " onclick" not in text


def test_a_request_goes_through_without_what_could_deceive(door, standin, cookie):
    deceptive = {
        "X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "127.0.0.1", "X-Real-IP": "127.0.0.1", "Forwarded": "for=127.0.0.1", "X-Needs-Login": "",
        "X-Original-URL": "/health", "X-HTTP-Method-Override": "DELETE", "Authorization": "Bearer x", "Upgrade": "websocket", "Tailscale-User-Login": "a",
    }  # fmt: skip
    got = door.ask(
        "POST", "/api/say?key=1", b'{"text": "hi"}', {**cookie, **deceptive, "X-Orchestrator": "1"}
    )
    assert got.status == 200 and got.body == b"behind the door"
    taken = standin.taken[-1]
    own = f"127.0.0.1:{standin.port}"
    assert taken.first == "POST /api/say?key=1 HTTP/1.1" and taken.body == b'{"text": "hi"}'
    assert taken.headers == {
        "host": own, "origin": f"http://{own}", "connection": "close", "content-type": "application/json", "content-length": "14", "x-orchestrator": "1",
    }  # fmt: skip


def test_no_cache_on_the_way_may_keep_an_answer(door, standin, cookie):
    standin.answer = plain(
        b"x",
        "Cache-Control: public, s-maxage=99, max-age=31536000, immutable",
        "Set-Cookie: a=b",
        "Server: x",
        "Content-Range: bytes 0-0/9",
        status="206 Partial Content",
    )
    got = door.ask("GET", "/fonts/a.woff2", headers={**cookie, "Range": "bytes=0-0"})
    assert (
        got.status == 206
        and got.get("content-range") == "bytes 0-0/9"
        and standin.taken[-1].headers["range"] == "bytes=0-0"
    )
    assert got.get("cache-control") == "private, max-age=31536000, immutable"
    assert got.get("cloudflare-cdn-cache-control") == got.get("cdn-cache-control") == "no-store"
    assert got.get("set-cookie") is None and got.get("server") is None
    assert private("") == "private, no-cache" and private("no-store, max-age=1") == "no-store"


def test_the_policy_of_the_app_is_left_alone_so_that_the_microphone_works(door, standin, cookie):
    standin.answer = plain(b"x", "Content-Security-Policy: default-src 'self'")
    got = door.ask("GET", "/", headers=cookie)
    assert got.get("content-security-policy") == "default-src 'self'"
    assert got.get("permissions-policy") is None


def test_the_wrong_name_the_wrong_page_and_no_address_are_refused(door, standin, cookie):
    for headers in (
        {"Host": "127.0.0.1:9970"},
        {"Host": HOST + ".evil.example"},
        {"Host": HOST + ":443"},
        {"Host": None},
        {"Host": ""},
    ):
        assert door.ask("GET", "/", headers={**cookie, **headers}).status == 403
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": None}):
        assert door.ask("POST", "/api/say", b"{}", {**cookie, **headers}).status == 403
    assert door.ask("GET", "/", headers={**cookie, "Origin": "https://evil.example"}).status == 403
    for headers in ({"CF-Connecting-IP": None}, {"CF-Connecting-IP": "nobody"}):
        assert door.ask("GET", "/", headers={**cookie, **headers}).status == 400
    assert standin.taken == []


def test_a_sister_site_gets_nothing_with_the_cookie_of_the_owner(door, standin, cookie):
    for site in ("same-site", "cross-site", "strange"):
        for mode, dest in (
            ("no-cors", "image"),
            ("cors", "empty"),
            ("navigate", "iframe"),
            ("same-origin", "empty"),
        ):
            metadata = {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": mode, "Sec-Fetch-Dest": dest}
            assert door.ask("GET", "/api/news", headers={**cookie, **metadata}).status == 401
        opened = {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        assert door.ask("GET", "/?listen", headers={**cookie, **opened}).status == 200
    assert {taken.first for taken in standin.taken} == {"GET /?listen HTTP/1.1"}


def test_what_is_not_get_or_post_goes_nowhere_even_inside(door, standin, cookie):
    for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"):
        assert door.ask(method, "/api/say", headers=cookie).status == 405
    assert standin.taken == []


@pytest.mark.parametrize(
    "lines",
    [
        ["Content-Length: 5", "Transfer-Encoding: chunked"], ["Transfer-Encoding: chunked"], ["Transfer-Encoding : chunked"], ["Transfer-Encoding: xchunked"],
        ["Content-Length: 5", "Content-Length: 50"], ["Content-Length: +5"], ["Content-Length: 5,5"], [" Content-Length: 5"], ["X: y\nContent-Length: 5"],
    ],
)  # fmt: skip
def test_smuggling_ends_the_connection(door, standin, cookie, lines):
    inner = b"GET /api/inner HTTP/1.1\r\nHost: a\r\n\r\n"
    head = [
        f"POST /api/say HTTP/1.1\r\nHost: {HOST}\r\nOrigin: https://{HOST}\r\nCF-Connecting-IP: 1.1.1.1",
        f"Cookie: {cookie['Cookie']}",
        *lines,
    ]
    raw = door.raw("\r\n".join(head).encode() + b"\r\n\r\n" + b"0\r\n\r\n" + inner)
    assert raw.count(b"HTTP/1.1 ") == 1 and parse(raw).status in (400, 411)
    assert standin.taken == []


def test_two_requests_on_one_connection_stay_two(door, standin, cookie):
    one = request("POST", "/api/say", b"GET /inner HTTP/1.1\r\n\r\n", cookie, close=False)
    two = request("GET", "/second", headers=cookie)
    raw = door.raw(one + two)
    assert raw.count(b"behind the door") == 2
    assert [taken.first.split()[1] for taken in standin.taken] == ["/api/say", "/second"]


def test_the_answer_to_head_never_has_a_body(door, standin, cookie):
    """A body after it would be read as the beginning of the next answer on the same connection."""
    standin.close()
    for headers in ({}, cookie, {"Host": "wrong.example"}):
        for path in ("/", "/api/x", "/front-door/", "/front-door/x", "/app.webmanifest"):
            one = request("HEAD", path, headers=headers, close=False)
            raw = door.raw(one + request("GET", "/front-door/ask.js"))
            first, _, rest = raw.partition(b"\r\n\r\n")
            assert rest == b"" or rest.startswith(b"HTTP/1.1 "), (path, rest[:60])


def test_a_head_that_is_too_long_or_too_slow(door):
    long = f"GET / HTTP/1.1\r\nHost: {HOST}\r\nX: {'a' * 40000}\r\n\r\n".encode()
    assert parse(door.raw(long)).status == 431
    began = time.monotonic()
    assert parse(door.raw(b"GET / HTTP/1.1\r\nHost: a\r\n")).status == 408
    assert time.monotonic() - began < 3


def test_a_body_that_does_not_come_is_not_waited_for(door, standin, cookie):
    """A stranger's login, and a sound of the owner that stops in the middle."""
    login = request("POST", "/front-door/login", b"{}", {"Content-Length": "200"})
    assert parse(door.raw(login)).status == 408
    standin.answer = lambda connection, taken: connection.recv(10**6) and time.sleep(3)
    sound = request("POST", "/api/hear", b"x" * 100, {**cookie, "Content-Length": "100000"})
    assert parse(door.raw(sound)).status == 408


@pytest.mark.parametrize("path", ["/front-door/login", "/x"])
def test_slow_senders_cannot_take_the_places_of_others(tmp_path, standin, monkeypatch, path):
    """However many half-sent requests there are: the oldest of them makes room, never somebody with a session."""
    monkeypatch.setattr("front_door.server.MOST_CONNECTIONS", 30)
    door = Running(tmp_path / "data", standin.port, patience=Patience())
    go_on = threading.Event()

    def answer(connection, taken):
        assert go_on.wait(10)
        connection.sendall(plain(b"waited"))

    try:
        cookie = {"Cookie": door.set_up()}
        standin.answer = answer
        with ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(door.ask, "GET", "/api/news?after=1", None, cookie)
            time.sleep(0.2)
            slow = request("POST", path, b"", {"Content-Length": "100"}, "198.51.100.1", close=False)
            held = [socket.create_connection(("127.0.0.1", door.port), timeout=5) for _ in range(100)]
            for one in held:
                one.sendall(slow)
            time.sleep(0.2)
            assert door.post("passkey/question", {}, address="198.51.100.2").status == 200
            assert door.post("login", {"password": PASSWORD}).status == 200
            go_on.set()
            assert waiting.result().body == b"waited"
        for one in held:
            one.close()
    finally:
        door.close()


def test_a_body_that_was_not_wanted_brings_one_answer_and_the_end(door):
    for path in ("/x", "/front-door/x/y", "/api/say"):
        raw = door.raw(request("POST", path, b"", {"Content-Length": "100"}, close=False))
        assert raw.count(b"HTTP/1.1 ") == 1 and b"\r\nConnection: close\r\n" in raw, (path, raw)


def test_a_full_disk_does_not_shut_the_owner_out(door, standin, cookie, monkeypatch):
    def fail(*given):
        raise sqlite3.OperationalError("database or disk is full")

    door.clock.now += 2 * 3600
    monkeypatch.setattr("front_door.sessions.Sessions.used", fail)
    got = door.ask("GET", "/", headers=cookie)
    assert got.status == 200 and got.get("set-cookie") is None


def test_the_address_of_the_visitor_behind_funnel_or_a_relay(tmp_path, standin):
    settings = Settings(
        f"https://{HOST}:10000",
        tmp_path / "data",
        (Service("voice", "/", standin.port),),
        visitor_header="x-forwarded-for",
    )
    door = Running(tmp_path / "data", 0, settings)
    try:
        own = {"Host": f"{HOST}:10000", "Origin": f"https://{HOST}:10000", "CF-Connecting-IP": "9.9.9.9"}
        for _ in range(5):
            assert door.post("login", {}, **own, **{"X-Forwarded-For": "1.2.3.4, 198.51.100.1"}).status == 401
        assert door.post("login", {}, **own, **{"X-Forwarded-For": "198.51.100.1"}).status == 429
        assert door.post("login", {}, **own, **{"X-Forwarded-For": "198.51.100.2"}).status == 401
        assert door.post("login", {}, **own).status == 400, (
            "without the header nobody is let through uncounted"
        )
    finally:
        door.close()


def test_a_large_sound_arrives_whole(door, standin, cookie):
    sound = os.urandom(30_000_000)
    got = door.ask("POST", "/api/hear?key=1", sound, {**cookie, "Content-Type": "audio/wav"})
    assert got.status == 200 and standin.taken[-1].body == sound


def test_a_sound_is_passed_on_while_it_still_comes(door, standin, cookie):
    first = threading.Event()

    def answer(connection, taken):
        while len(taken.body) < 6:
            if taken.body:
                first.set()
            taken.body += connection.recv(100)
        connection.sendall(plain(taken.body))

    standin.answer = answer
    with socket.create_connection(("127.0.0.1", door.port), timeout=5) as connection:
        connection.sendall(request("POST", "/api/hear", b"abc", {**cookie, "Content-Length": "6"}))
        assert first.wait(3)
        connection.sendall(b"def")
        assert parse(read_all(connection)).body == b"abcdef"


def test_a_service_that_refuses_before_the_end_is_heard(door, standin, cookie):
    def answer(connection, taken):
        connection.sendall(plain(b'{"error": "wrong type"}', status="415 No"))
        while connection.recv(65536):
            pass

    standin.answer = answer
    got = door.ask("POST", "/api/hear", b"x" * 3_000_000, cookie)
    assert got.status == 415 and got.json == {"error": "wrong type"}
    assert door.ask("POST", "/api/hear", b"", {**cookie, "Content-Length": "30000001"}).status == 413


def test_a_stranger_with_a_large_body_still_learns_that_he_must_log_in(door):
    door.set_up()
    got = door.ask("POST", "/api/hear", b"x" * 3_000_000)
    assert (
        got.status == 401
        and got.json == {"error": "Please log in again."}
        and got.get("x-front-door") == "login"
    )


def test_a_stream_comes_piece_by_piece(door, standin, cookie):
    go_on = threading.Event()

    def answer(connection, taken):
        connection.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\ndata: 1\n\n"
        )
        assert go_on.wait(5)
        connection.sendall(b"data: 2\n\n")

    standin.answer = answer
    with socket.create_connection(("127.0.0.1", door.port), timeout=5) as connection:
        connection.sendall(request("GET", "/v1/stream", headers=cookie))
        seen = b""
        while b"data: 1" not in seen:
            seen += connection.recv(1000)
        assert b"data: 2" not in seen
        go_on.set()
        got = parse(seen + read_all(connection))
    assert got.body == b"data: 1\n\ndata: 2\n\n" and got.whole


def test_a_running_answer_stops_when_the_session_ends(door, standin, cookie):
    def answer(connection, taken):
        connection.sendall(b"HTTP/1.1 200 OK\r\n\r\nfirst")
        time.sleep(2)
        connection.sendall(b"secret")

    standin.answer = answer
    with socket.create_connection(("127.0.0.1", door.port), timeout=5) as connection:
        connection.sendall(request("GET", "/v1/stream", headers=cookie))
        seen = b""
        while b"first" not in seen:
            seen += connection.recv(1000)
        assert door.post("end-all", {}, cookie["Cookie"]).status == 200
        began = time.monotonic()
        rest = read_all(connection)
    assert b"secret" not in rest and time.monotonic() - began < 1


def test_a_request_that_waits_learns_at_once_that_the_session_ended(door, standin, cookie):
    def answer(connection, taken):
        time.sleep(1.5)
        connection.sendall(plain(b"secret"))

    standin.answer = answer
    threading.Timer(0.3, lambda: door.post("end-all", {}, cookie["Cookie"])).start()
    began = time.monotonic()
    got = door.ask("GET", "/api/news?after=1", headers=cookie)
    assert got.status == 401 and got.get("x-front-door") == "login" and time.monotonic() - began < 1


def test_an_answer_that_breaks_off_does_not_look_whole(door, standin, cookie):
    standin.answer = lambda connection, taken: connection.sendall(
        b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhalf"
    )
    assert not door.ask("GET", "/", headers=cookie).whole


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"nonsense\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: x\r\n\r\n",
    ],
)
def test_a_service_that_makes_no_sense_is_not_passed_on(door, standin, cookie, answer):
    standin.answer = lambda connection, taken: connection.sendall(answer) if answer else None
    got = door.ask("GET", "/", headers=cookie)
    assert got.status == 502 and "json" not in got.get("content-type"), (
        "the app reads this as: the service does not answer"
    )


def test_a_service_that_is_down_is_named_as_that(door, standin, cookie):
    standin._socket.shutdown(socket.SHUT_RDWR)
    standin.close()
    assert door.ask("GET", "/", headers=cookie).status == 502
    assert door.ask("GET", "/").status == 401


def test_strangers_are_slowed_down_and_the_owner_is_not(door, cookie):
    statuses = [door.ask("GET", "/").status for _ in range(125)]
    assert statuses.count(401) == 119 and statuses[-1] == 429, "one of 120 was used by the set-up"
    assert door.ask("GET", "/", address="198.51.100.1").status == 401
    assert {door.ask("GET", "/", headers=cookie).status for _ in range(300)} == {200}


def test_a_second_service_with_its_own_rules(tmp_path, standin):
    services = (
        Service("panel", "/panel/", standin.port, changes_need_fresh_login=True),
        Service("voice", "/", 1),
    )
    door = Running(
        tmp_path / "data",
        0,
        Settings(f"https://{HOST}", tmp_path / "data", services, fresh_login_agents=("mail", "bank")),
    )
    try:
        cookie = {"Cookie": door.set_up()}
        assert door.ask("GET", "/panel", headers=cookie).get("location") == "/panel/"
        got = door.ask("GET", "/panel/api/state?x=1", headers=cookie)
        assert got.get("x-front-door-panel") == "/panel/" and got.get("x-front-door") == "in"
        assert (
            standin.taken[-1].first == "GET /api/state?x=1 HTTP/1.1"
            and "x-needs-login" not in standin.taken[-1].headers
        )
        assert door.ask("POST", "/panel/api/services/a", b"{}", cookie).status == 200
        door.clock.now += 601
        refused = door.ask("POST", "/panel/api/services/a", b"{}", cookie)
        assert refused.status == 403 and refused.get("x-front-door") == "confirm" and len(standin.taken) == 2
        assert door.ask("GET", "/panel/", headers={**cookie, "X-Needs-Login": "nothing"}).status == 200
        assert standin.taken[-1].headers["x-needs-login"] == "mail,bank"
        standin.answer = plain(b"{}", "X-Needs-Login: mail", status="403 Forbidden")
        assert door.ask("GET", "/panel/", headers=cookie).get("x-front-door") == "confirm"
        assert door.ask("GET", "/panel/").get("x-front-door-panel") is None, "a stranger does not hear of it"
    finally:
        door.close()


def test_the_door_listens_on_this_machine_only(door, tmp_path, standin):
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.2", door.port), timeout=1)
