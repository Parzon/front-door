"""Passkeys through the whole door, with a phone made of arithmetic. The real browser is in test_in_chrome.py."""

import copy
from dataclasses import replace

import pytest
from authenticator import PRESENT, Phone
from door import HOST, ORIGIN, PASSWORD
from fido2.utils import websafe_encode


@pytest.fixture
def phone():
    return Phone(ORIGIN, HOST)


@pytest.fixture
def known(door, phone):
    """A phone that the door knows, and the cookie of the session that added it."""
    cookie = door.set_up()
    options = door.post("passkey/offer", {}, cookie).json
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert options["authenticatorSelection"]["authenticatorAttachment"] == "platform"
    assert door.post("passkey/add", phone.create(options), cookie).status == 200
    return cookie


def log_in(door, phone, change=lambda answer: None, **more):
    answer = phone.get(door.post("passkey/question", {}).json)
    change(answer)
    return door.post("passkey/login", answer, **more)


def test_a_known_phone_gets_in_with_one_look(door, phone, known):
    got = log_in(door, phone)
    assert got.status == 200
    assert door.ask("GET", "/", headers={"Cookie": got.cookie}).status == 200


def test_the_question_names_no_key_and_is_never_the_same(door, known):
    one, two = (door.post("passkey/question", {}).json for _ in range(2))
    assert one["challenge"] != two["challenge"]
    assert not one.get("allowCredentials") and one["userVerification"] == "required" and one["rpId"] == HOST


def test_an_answer_counts_once(door, phone, known):
    answer = phone.get(door.post("passkey/question", {}).json)
    assert door.post("passkey/login", answer).status == 200
    assert door.post("passkey/login", answer).status == 401


def test_an_old_question_does_not_count(door, phone, known):
    answer = phone.get(door.post("passkey/question", {}).json)
    door.clock.now += 5 * 60
    assert door.post("passkey/login", answer).status == 401


@pytest.mark.parametrize(
    "false",
    [
        {"flags": PRESENT},
        {"flags": 0},
        {"origin": "https://evil.example"},
        {"origin": "http://agent.example.org"},
        {"origin": "https://sub.agent.example.org"},
        {"name": "evil.example"},
        {"cross_origin": True},
        {"id": b"unknown"},
        {"key": Phone(ORIGIN, HOST).key},
    ],
    ids=str,
)
def test_a_false_phone_stays_outside(door, phone, known, false):
    assert log_in(door, replace(phone, **false)).status == 401


def test_a_broken_answer_stays_outside(door, phone, known):
    def change(part, value):
        def do(answer):
            answer["response"][part] = value

        return do

    good = phone.get(door.post("passkey/question", {}).json)
    foreign = phone.get({"challenge": "AAAA" * 14})
    for answer in (
        {},
        {"id": 1},
        {**good, "rawId": None},
        {**good, "response": []},
        foreign,
    ):
        assert door.post("passkey/login", copy.deepcopy(answer), address="198.51.100.1").status == 401
    for part, value in (
        ("signature", ""),
        ("signature", 7),
        ("authenticatorData", "AA"),
        ("clientDataJSON", "e30"),
        ("clientDataJSON", "%%%"),
        ("clientDataJSON", websafe_encode(b"[" * 11000)),
    ):
        assert log_in(door, phone, change(part, value), address="198.51.100.2").status == 401
    assert log_in(door, phone).status == 200


def test_a_question_for_adding_is_not_one_for_logging_in(door, phone, known):
    assert door.post("passkey/login", phone.get(door.post("passkey/offer", {}, known).json)).status == 401
    other = Phone(ORIGIN, HOST)
    assert door.post("passkey/add", other.create(door.post("passkey/question", {}).json), known).status == 400
    second = door.post("login", {"password": PASSWORD}).cookie
    assert (
        door.post("passkey/add", other.create(door.post("passkey/offer", {}, second).json), known).status
        == 400
    )


def test_a_key_that_was_copied_is_noticed(door, phone, known):
    phone.counter = 5
    assert log_in(door, phone).status == 200
    phone.counter = 5
    assert log_in(door, phone).status == 401
    phone.counter = 6
    assert log_in(door, phone).status == 200


def test_a_key_is_added_only_soon_after_the_password(door, known):
    door.clock.now += 11 * 60
    refused = door.post("passkey/offer", {}, known)
    assert refused.status == 403 and refused.get("x-front-door") == "confirm"
    assert door.post("passkey/add", {}, known).status == 403
    confirmed = door.post("login", {"password": PASSWORD}, known)
    assert confirmed.status == 200 and confirmed.get("set-cookie") is None, "the session stays the same"
    assert door.post("passkey/offer", {}, known).status == 200


def test_strangers_cannot_add_a_key(door):
    door.set_up()
    assert door.post("passkey/offer", {}).status == 401
    assert door.post("passkey/add", {}).status == 401


def test_the_key_goes_on_while_the_password_is_closed_for_all(door, phone, known):
    for i in range(31):
        door.post("login", {"password": "wrong"}, address=f"198.51.100.{i}")
    assert door.post("login", {"password": PASSWORD}).status == 429
    assert log_in(door, phone).status == 200


def test_false_keys_of_one_address_are_slowed_down(door, phone, known):
    got = [door.post("passkey/login", {}, address="198.51.100.1").status for _ in range(21)]
    assert got == [401] * 20 + [429]
    assert log_in(door, phone).status == 200


def test_a_new_name_keeps_the_password_and_lets_go_of_keys_and_sessions(door, phone, known, tmp_path):
    from front_door.house import House

    house = House(replace(door.settings, origin="https://new.example.net"), door.clock())
    assert house.passkeys.count() == 0 and house.sessions.all(door.clock()) == [] and house.owner.is_set_up
    house.close()
    assert door.ask("GET", "/", headers={"Cookie": known}).status == 401
    assert log_in(door, phone).status == 401


def test_a_new_set_up_takes_the_keys_away(door, phone, known):
    door.set_up()
    assert log_in(door, phone).status == 401
