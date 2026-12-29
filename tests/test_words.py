from zoneinfo import ZoneInfo

from front_door.record import Event
from front_door.sessions import Session
from front_door.tries import Blocked
from front_door.words import State, spoken, status

NOW = 1_800_000_000.0
ZONE = ZoneInfo("Asia/Kolkata")
QUIET = State(
    NOW, True, 1, [Session(1, "iPhone, Chrome", "203.0.113.7", NOW - 7200, NOW, NOW)], [], None, [], []
)


def busy():
    tried = [
        Event(NOW - 60, "wrong-password", "198.51.100.1", "", 5),
        Event(NOW - 60, "blocked", "198.51.100.1", "", 1),
        Event(NOW - 3 * 86400, "wrong-password", "198.51.100.2", "", 1),
    ]
    came = [Event(NOW - 7200, "login-passkey", "203.0.113.7", "iPhone, Chrome", 1)]
    return State(NOW, True, 1, QUIET.sessions, [Blocked("198.51.100.1", NOW + 600)], None, came, tried, True)


def test_did_anybody_try_to_get_in():
    assert spoken("did anybody try to get in", QUIET, ZONE) == (
        "In the last 24 hours nobody tried to get in.",
        "",
    )
    reply, show = spoken("did anybody try to get in", busy(), ZONE)
    assert reply == (
        "In the last 24 hours there were 5 wrong tries from 1 address. Nobody logged in from there afterwards. 1 address is blocked."
        " The last login was from an iPhone, 2 hours ago."
    )
    assert "198.51.100.1" in show and "198.51.100.2" not in show
    assert "6 wrong tries from 2 addresses" in spoken("and this week?", busy(), ZONE)[0]


def test_a_login_from_an_address_that_guessed_is_not_hidden():
    state = busy()
    state.came.insert(0, Event(NOW - 30, "login-password", "198.51.100.1", "Linux, Chrome", 1))
    assert (
        "The same address logged in afterwards. Was that you?"
        in spoken("did anybody try to get in", state, ZONE)[0]
    )
    assert "Was that you?" in status(state, ZONE)


def test_which_devices_are_logged_in():
    assert spoken("Which devices are logged in?", QUIET, ZONE)[0] == "1 device logged in: iPhone, Chrome."


def test_the_status_says_what_must_be_done():
    text = status(State(NOW, False, 0, [], [], NOW + 60, [], [], False), ZONE)
    assert (
        "DOES NOT ANSWER" in text
        and "front-door setup" in text
        and "closed for everybody" in text
        and "No device" in text
    )
    assert "198.51.100.1" in status(busy(), ZONE)
