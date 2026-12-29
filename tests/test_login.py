"""Logging in, being refused, being blocked: through the whole door, with a clock that the test moves."""

import socket
import threading
import time

import pytest
from door import HOST, ORIGIN, PASSWORD, parse, read_all, request

MINUTE, HOUR, DAY = 60, 3600, 24 * 3600


def test_the_set_up_works_once_and_lets_the_owner_in(door):
    house = door.house()
    code = house.begin_set_up(door.clock())
    house.close()
    first = door.post("set-up", {"code": code, "password": PASSWORD})
    assert first.status == 200 and first.json["ok"]
    assert door.ask("GET", "/", headers={"Cookie": first.cookie}).body == b"behind the door"
    assert door.post("set-up", {"code": code, "password": "another long password"}).status == 403
    assert door.post("login", {"password": PASSWORD}).status == 200
    assert door.post("login", {"password": "another long password"}).status == 401


def test_a_code_ends_after_half_an_hour_and_with_the_next_one(door):
    house = door.house()
    old = house.begin_set_up(door.clock())
    new = house.begin_set_up(door.clock())
    assert door.post("set-up", {"code": old, "password": PASSWORD}).status == 403
    door.clock.now += 30 * MINUTE
    assert door.post("set-up", {"code": new, "password": PASSWORD}).status == 403
    assert door.post("set-up", {"code": "", "password": PASSWORD}).status == 403
    house.close()


@pytest.mark.parametrize(
    "password",
    ["", "short", "elevenchars", "password1234", "PASSWORD1234", "ababababababab", "qwertyuiopasdfgh", "agent-example-1", "x" * 201, 7, None],
)  # fmt: skip
def test_a_weak_password_is_refused_and_the_code_stays_good(door, password):
    house = door.house()
    code = house.begin_set_up(door.clock())
    house.close()
    answer = door.post("set-up", {"code": code, "password": password})
    assert answer.status == 400 and answer.json["error"]
    assert door.post("set-up", {"code": code, "password": PASSWORD}).status == 200


def test_the_cookie_is_as_strict_as_a_cookie_can_be(door):
    door.set_up()
    cookie = door.post("login", {"password": PASSWORD}).get("set-cookie")
    name, *parts = cookie.split("; ")
    assert name.startswith("__Host-")
    assert set(parts) == {"Path=/", f"Max-Age={30 * DAY}", "Secure", "HttpOnly", "SameSite=Strict"}


def test_every_wrong_login_looks_the_same_and_takes_as_long(door):
    before = door.post("login", {"password": PASSWORD}, address="198.51.100.9")
    door.set_up()
    wrong = [
        door.post("login", value, address=f"198.51.100.{i}")
        for i, value in enumerate(
            [{"password": "wrong"}, {"password": ""}, {}, {"password": 5}, {"password": "x" * 9000}, {"password": PASSWORD + " "}, {"password": "\ud800"}]
        )
    ]  # fmt: skip
    key = door.post("passkey/login", {"id": "x"}, address="198.51.100.10")
    assert {(one.status, one.body) for one in [before, *wrong, key]} == {(401, before.body)}
    assert {name for name, _ in before.headers} == {name for name, _ in key.headers}
    assert len(door.slept) == 9 and all(0.5 < seconds <= 1 for seconds in door.slept), door.slept


def test_five_wrong_tries_and_then_longer_and_longer_pauses(door):
    door.set_up()
    for pause in (15 * MINUTE, HOUR, 4 * HOUR):
        assert [door.post("login", {"password": "wrong"}).status for _ in range(6)] == [401] * 5 + [429]
        assert door.post("login", {"password": PASSWORD}).status == 429, "not even the right one"
        door.clock.now += pause - 5
        refused = door.post("login", {"password": PASSWORD})
        assert refused.status == 429 and int(refused.get("retry-after")) <= 6
        door.clock.now += 10
    assert door.post("login", {"password": PASSWORD}).status == 200
    assert door.post("login", {"password": "wrong"}).status == 401, "a right one begins anew"


def test_the_pauses_of_one_address_do_not_touch_another(door):
    door.set_up()
    for i in range(6):
        door.post("login", {"password": "wrong"}, address=f"2001:db8:1:2::{i}")
    assert door.post("login", {"password": PASSWORD}, address="2001:db8:1:2:ffff::1").status == 429, (
        "the same line"
    )
    assert door.post("login", {"password": PASSWORD}, address="2001:db8:1:3::1").status == 200


def test_after_thirty_tries_of_all_the_password_closes_but_the_owner_stays_in(door):
    cookie = door.set_up()
    tries = [door.post("login", {"password": "wrong"}, address=f"198.51.100.{i}").status for i in range(31)]
    assert tries == [401] * 30 + [429]
    assert door.post("login", {"password": PASSWORD}).status == 429
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 200
    assert door.post("passkey/question", {}).status == 200
    door.clock.now += HOUR + 1
    assert door.post("login", {"password": PASSWORD}).status == 200


def test_a_hundred_tries_at_the_same_moment_are_not_free(door):
    door.set_up()
    statuses = []

    def guess():
        statuses.append(door.post("login", {"password": "wrong"}).status)

    threads = [threading.Thread(target=guess) for _ in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(statuses) == [401] * 5 + [429] * 35


def test_the_command_line_lets_an_address_in_again(door):
    door.set_up()
    for _ in range(5):
        door.post("login", {"password": "wrong"})
    house = door.house()
    assert [one.address for one in house.tries.blocked(door.clock())] == ["203.0.113.7"]
    assert house.tries.unblock("203.0.113.7", door.clock())
    assert not house.tries.unblock("203.0.113.7", door.clock())
    house.close()
    assert door.post("login", {"password": PASSWORD}).status == 200


def test_a_session_lasts_thirty_days_unused_and_ninety_at_most(door):
    cookie = door.set_up()
    began = door.clock.now
    other = door.post("login", {"password": PASSWORD}).cookie
    door.clock.now = began + 29 * DAY
    again = door.ask("GET", "/", headers={"Cookie": cookie})
    assert again.status == 200 and f"Max-Age={30 * DAY}" in again.get("set-cookie") and again.cookie == cookie
    assert door.ask("GET", "/", headers={"Cookie": cookie}).get("set-cookie") is None, (
        "once an hour is enough"
    )
    door.clock.now = began + 31 * DAY
    assert door.ask("GET", "/", headers={"Cookie": other}).status == 401
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 200
    door.clock.now = began + 59 * DAY
    door.ask("GET", "/", headers={"Cookie": cookie})
    door.clock.now = began + 88 * DAY
    assert f"Max-Age={2 * DAY}" in door.ask("GET", "/", headers={"Cookie": cookie}).get("set-cookie")
    door.clock.now = began + 90 * DAY
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 401


def test_devices_are_listed_and_ended(door):
    phone = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 27_3 like Mac OS X) CriOS/150 Mobile Safari/604.1"
    }
    cookie = door.set_up()
    other = door.post("login", {"password": PASSWORD}, **phone).cookie
    listed = door.post("devices", {}, cookie).json["devices"]
    assert [(one["device"], one["is_this"]) for one in listed] == [
        ("iPhone, Chrome", False),
        ("Unknown device", True),
    ]
    assert door.post("end", {"id": listed[0]["id"]}, cookie).status == 200
    assert door.post("end", {"id": listed[0]["id"]}, cookie).status == 404
    for strange in ("1", None, True, 2**70, -1, [1]):
        assert door.post("end", {"id": strange}, cookie).status == 404
    assert door.ask("GET", "/", headers={"Cookie": other}).status == 401
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 200
    assert "Max-Age=0" in door.post("leave", {}, cookie).get("set-cookie")
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 401


def test_log_out_everywhere_and_a_new_set_up_end_everything(door):
    cookies = [door.set_up(), door.post("login", {"password": PASSWORD}).cookie]
    assert door.post("end-all", {}, cookies[0]).status == 200
    assert [door.ask("GET", "/", headers={"Cookie": one}).status for one in cookies] == [401, 401]
    cookie = door.post("login", {"password": PASSWORD}).cookie
    house = door.house()
    house.begin_set_up(door.clock())
    house.close()
    assert door.ask("GET", "/", headers={"Cookie": cookie}).status == 401
    assert door.post("login", {"password": PASSWORD}).status == 401, "the old password is gone at once"


def test_a_login_that_is_under_way_does_not_outlive_a_new_set_up(door, monkeypatch):
    """The owner runs setup --again because somebody knows the password: at that moment one of his logins is checked."""
    from front_door import password

    cookie = door.set_up()
    checked = password.is_right

    def check_slowly(given, kept):
        right = checked(given, kept)
        house = door.house()
        house.begin_set_up(door.clock())
        house.close()
        return right

    monkeypatch.setattr(password, "is_right", check_slowly)
    got = door.post("login", {"password": PASSWORD})
    assert got.status == 401 and not got.cookie
    monkeypatch.setattr(password, "is_right", checked)
    cookie = door.set_up()
    monkeypatch.setattr(password, "is_right", check_slowly)
    assert door.post("login", {"password": PASSWORD}, cookie).status == 401, "nor does it confirm a session"


def test_a_question_that_comes_slowly_does_not_outlive_its_session(door):
    """The head arrives with a good session, the body only after all sessions were ended."""
    cookie = door.set_up()
    raw = request("POST", "/front-door/passkey/offer", b"{}", {"Cookie": cookie})
    with socket.create_connection(("127.0.0.1", door.port), timeout=5) as connection:
        connection.sendall(raw[:-1])
        time.sleep(0.1)
        house = door.house()
        house.begin_set_up(door.clock())
        house.close()
        connection.sendall(raw[-1:])
        assert parse(read_all(connection)).status == 401


def test_the_record_says_what_happened_and_no_secret(door, tmp_path):
    cookie = door.set_up()
    for _ in range(7):
        door.post("login", {"password": "my-guess-of-today"})
    shown = door.post("devices", {}, cookie).json
    assert [one["text"] for one in shown["came"]][:1] == ["Logged in with the password"]
    told = {one["text"]: one["times"] for one in shown["tried"]}
    assert (
        told["Wrong password"] == 5
        and told["Address blocked for a while"] == 1
        and told["Tried although blocked"] == 2
    )
    kept = b"".join(file.read_bytes() for file in (tmp_path / "data").iterdir())
    for secret in (PASSWORD, "my-guess-of-today", cookie.partition("=")[2]):
        assert secret.encode() not in kept
    assert all(file.stat().st_mode & 0o777 == 0o600 for file in (tmp_path / "data").iterdir())
    assert (tmp_path / "data").stat().st_mode & 0o777 == 0o700


def test_a_flood_of_strangers_neither_fills_the_disk_nor_hides_a_login(door):
    house = door.house()
    house.record.add("login-password", door.clock(), "192.0.2.66", "Linux, Chrome")
    house.record.add("set-up-begun", door.clock())
    for i in range(1000):
        house.record.add("wrong-password", door.clock(), f"2001:db8:{i:x}::/64")
    assert len(house.record.tried(0)) == 201
    for i in range(1000):
        house.record.add("wrong-passkey", door.clock(), f"2001:db8:{i:x}::/64")
    door.clock.now += 10
    house.record.add("wrong-passkey", door.clock(), "203.0.113.7")
    house.record.add("renamed", door.clock())
    tried, came = house.record.tried(0), house.record.came(0)
    house.close()
    assert len(tried) == 202 and sum(one.times for one in tried) == 2001, "every one is counted"
    assert [(one.kind, one.address) for one in came] == [
        ("renamed", ""),
        ("set-up-begun", ""),
        ("login-password", "192.0.2.66"),
    ]


def test_login_needs_our_own_page(door):
    door.set_up()
    for headers in (
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": None},
        {"Origin": ORIGIN + ".evil.example"},
        {"Origin": f"http://{HOST}"},
    ):
        assert door.post("login", {"password": PASSWORD}, **headers).status == 403
    assert door.post("login", {"password": PASSWORD}, **{"Content-Type": "text/plain"}).status == 415
    assert door.post("login", {"password": PASSWORD}).status == 200, "none of these was counted as a try"
