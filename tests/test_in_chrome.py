"""The pages in a real Chrome, at the real name over TLS, with Chrome's own passkey device."""

import os

import pytest
from chrome import PROGRAM, Chrome
from door import HOST, ORIGIN, PASSWORD, plain
from edge import Edge

if PROGRAM is None and not os.environ.get("GITHUB_ACTIONS"):
    pytest.skip("Chrome is not here, so the pages were NOT tried in a browser", allow_module_level=True)

OTHER, SISTER = "evil.test", "sister.example.org"
APP = b"""<!doctype html><title>App</title><h1>The app</h1><a href="/front-door/">Devices</a>"""
IN = "document.querySelector('h1')?.textContent === 'The app'"
LOGIN = "document.getElementById('login')?.hidden === false"
ID = "document.getElementById('{}')"


@pytest.fixture
def edge(door, tmp_path):
    edge = Edge([HOST, OTHER, SISTER], door.port, tmp_path)
    edge.pages[OTHER.encode()] = edge.pages[SISTER.encode()] = (
        b"<!doctype html><title>Evil</title><h1>Evil</h1>"
    )
    yield edge
    edge.close()


@pytest.fixture
def browser(door, standin, edge):
    standin.answer = plain(APP, "Content-Type: text/html", "Content-Security-Policy: default-src 'self'")
    opened = []

    def begin(looks=True):
        opened.append(Chrome(edge.flags, looks))
        return opened[-1]

    yield begin
    for chrome in opened:
        problems = chrome.problems
        chrome.close()
        assert problems == []


def set_up_address(door):
    house = door.house()
    code = house.begin_set_up(door.clock())
    house.close()
    return f"{ORIGIN}/?listen#set-up={code}"


def log_in(chrome, password=PASSWORD):
    chrome.until(LOGIN)
    chrome.type(ID.format("password"), password)
    chrome.click("document.querySelector('#password-form button')")


def test_from_the_set_up_to_one_tap(door, browser):
    chrome = browser()
    chrome.open(set_up_address(door))
    chrome.type(ID.format("new"), "password1234")
    chrome.type(ID.format("again"), "password1234")
    assert "#" not in chrome.run("location.href"), "the code is not left in the address"
    chrome.click("document.querySelector('#set-up-form button')")
    chrome.until("document.getElementById('line').textContent.includes('Many people')")
    chrome.run("for (const id of ['new', 'again']) document.getElementById(id).value = ''")
    chrome.type(ID.format("new"), PASSWORD)
    chrome.type(ID.format("again"), PASSWORD)
    chrome.click("document.querySelector('#set-up-form button')")
    chrome.click(ID.format("add"))
    chrome.until(IN)
    assert chrome.run("location.href") == f"{ORIGIN}/"
    assert chrome.run("document.cookie") == "", "no script can read the session"

    chrome.open(f"{ORIGIN}/front-door/")
    chrome.until(
        "document.querySelectorAll('#devices li').length === 1 && document.getElementById('devices').textContent.includes('this one')"
    )
    assert "Face ID or a fingerprint was added" in chrome.run("document.getElementById('came').textContent")
    chrome.click(ID.format("leave"))
    chrome.until(LOGIN)
    chrome.open(f"{ORIGIN}/some/page?listen&a=1")
    chrome.until(LOGIN)
    chrome.click(ID.format("face"))
    chrome.until(IN)
    assert chrome.run("location.href") == f"{ORIGIN}/some/page?listen&a=1", "back to where the owner was"


def test_a_question_that_ran_out_does_not_make_the_key_forgotten(door, browser):
    door.set_up()
    chrome = browser()
    chrome.open(f"{ORIGIN}/")
    log_in(chrome)
    chrome.click(ID.format("add"))
    chrome.until(IN)
    chrome.open(f"{ORIGIN}/front-door/")
    chrome.click(ID.format("leave"))
    chrome.until(LOGIN)
    chrome.until(
        "performance.getEntriesByName(location.origin + '/front-door/passkey/question').length === 1"
    )
    door.clock.now += 6 * 60
    chrome.click(ID.format("face"))
    chrome.until("document.getElementById('line').textContent.startsWith('That did not work')")
    assert chrome.run("localStorage.getItem('front-door-key')") == "1"
    chrome.click(ID.format("face"))
    chrome.until(IN)


def test_a_device_whose_key_is_gone_is_offered_a_new_one(door, browser):
    door.set_up()
    first = browser()
    first.open(f"{ORIGIN}/")
    log_in(first)
    first.click(ID.format("add"))
    first.until(IN)
    door.set_up()  # everything new, and another device has a key
    second = browser()
    second.open(f"{ORIGIN}/")
    log_in(second)
    second.click(ID.format("add"))
    second.until(IN)
    first.open(f"{ORIGIN}/")
    first.until(LOGIN)
    first.click(ID.format("face"))
    first.until("document.getElementById('line').textContent.startsWith('That did not work')")
    log_in(first)
    first.click(ID.format("add"))
    first.until(IN)
    first.open(f"{ORIGIN}/front-door/")
    first.click(ID.format("leave"))
    first.until(LOGIN)
    first.click(ID.format("face"))
    first.until(IN)


def test_a_wrong_password_is_said_and_the_right_one_leads_on(door, browser):
    door.set_up()
    chrome = browser(looks=False)
    chrome.open(f"{ORIGIN}/?listen")
    log_in(chrome, "a wrong one")
    chrome.until("document.getElementById('line').textContent === 'That did not work. Try again.'")
    assert (401, f"{ORIGIN}/?listen") in chrome.answers
    chrome.type(ID.format("password"), PASSWORD)
    chrome.click("document.querySelector('#password-form button')")
    chrome.until(IN)
    assert chrome.run("location.search") == "?listen"


@pytest.mark.parametrize("other", [OTHER, SISTER])
def test_a_link_from_another_page_does_not_ask_again(door, browser, other):
    """SameSite=Strict keeps the cookie out of the first request; the login page notices that the owner is inside."""
    door.set_up()
    chrome = browser(looks=False)
    chrome.open(f"{ORIGIN}/")
    log_in(chrome)
    chrome.until(IN)
    chrome.open(f"https://{other}/")
    chrome.until("document.title === 'Evil'")
    chrome.run(f"location.href = '{ORIGIN}/?listen'")
    chrome.until(f"{IN} && location.search === '?listen'")


@pytest.mark.parametrize("other", [OTHER, SISTER])
def test_a_page_of_somebody_else_can_do_nothing(door, standin, browser, other):
    door.set_up()
    chrome = browser(looks=False)
    chrome.open(f"{ORIGIN}/")
    log_in(chrome)
    chrome.until(IN)
    standin.taken.clear()
    chrome.open(f"https://{other}/")
    chrome.until("document.title === 'Evil'")
    chrome.run(
        f"""Promise.allSettled([
          fetch('{ORIGIN}/api/say', {{ method: 'POST', credentials: 'include', mode: 'no-cors', body: '{{}}' }}),
          fetch('{ORIGIN}/front-door/end-all', {{ method: 'POST', credentials: 'include', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}' }}),
          fetch('{ORIGIN}/api/news', {{ credentials: 'include', mode: 'no-cors' }}),
          new Promise((done) => {{ const f = document.createElement('iframe'); f.src = '{ORIGIN}/'; f.onload = done; document.body.append(f); }}),
          new Promise((done) => {{ const f = document.createElement('form'); f.method = 'post'; f.enctype = 'text/plain'; f.target = 'x'; f.action = '{ORIGIN}/api/stop';
            document.body.append(f); f.submit(); setTimeout(done, 500); }}),
        ]).then(() => 1)"""
    )
    assert [taken.first for taken in standin.taken if "favicon" not in taken.first] == []
    chrome.problems.clear()  # what Chrome says about the other page
    chrome.open(f"{ORIGIN}/")
    chrome.until(IN)


def test_the_question_inside_the_app(door, browser):
    """confirm.js as the app and the panel use it, under the policy of the app."""
    door.set_up()
    chrome = browser()
    chrome.open(f"{ORIGIN}/")
    log_in(chrome)
    chrome.click(ID.format("add"))
    chrome.until(IN)
    door.clock.now += 3600
    offer = "fetch('/front-door/passkey/offer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then((r) => r.status + ' ' + r.headers.get('x-front-door'))"
    assert chrome.run(offer) == "403 confirm"
    ask = "void import('/front-door/confirm.js').then((m) => m.confirmOwner()).then((yes) => { globalThis.said = yes; })"
    button = "[...document.body.lastElementChild.shadowRoot.querySelectorAll('button')].find((b) => b.textContent === '{}')"
    chrome.run(ask)
    chrome.click(button.format("Cancel"))
    chrome.until("globalThis.said === false")
    chrome.run(ask)
    chrome.until(
        "getComputedStyle(document.body.lastElementChild.shadowRoot.querySelector('dialog')).borderRadius === '18px'"
    )
    chrome.click(button.format("Use Face ID"))
    chrome.until("globalThis.said === true")
    assert chrome.run(offer) == "200 in"
    door.clock.now += 3600
    chrome.run(f"globalThis.said = null; {ask}")
    chrome.until("Boolean(document.body.lastElementChild.shadowRoot)")
    chrome.type("document.body.lastElementChild.shadowRoot.querySelector('input')", PASSWORD)
    chrome.click(button.format("Use the password"))
    chrome.until("globalThis.said === true")


def test_no_connection_is_said(door, edge, browser):
    door.set_up()
    chrome = browser(looks=False)
    chrome.open(f"{ORIGIN}/")
    chrome.until(LOGIN)
    edge.port = 1
    log_in(chrome)
    chrome.until("document.getElementById('line').textContent.startsWith('No connection')")
