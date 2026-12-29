import time

import pytest

from front_door.head import MOST_HEADERS, Head, RefusedError, body_length, read_answer, read_request


def test_a_plain_request_is_read():
    head = read_request(
        b"POST /api/hear?key=1&x=//%zz HTTP/1.1\r\nHost: a.example\r\nX-Two:  spaced out \t\r\nEmpty:\r\nContent-Length: 12"
    )
    assert (head.method, head.path, head.target) == ("POST", "/api/hear", "/api/hear?key=1&x=//%zz")
    assert head.get("x-two") == "spaced out"
    assert head.get("empty") == ""
    assert head.get("missing") is None
    assert body_length(head) == 12


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"GET / HTTP/1.0\r\nHost: a",
        b"GET / HTTP/2\r\nHost: a",
        b"GET  / HTTP/1.1\r\nHost: a",
        b"get / HTTP/1.1\r\nHost: a",
        b"GET http://other.example/ HTTP/1.1\r\nHost: a",
        b"GET * HTTP/1.1\r\nHost: a",
        b"CONNECT a:443 HTTP/1.1\r\nHost: a",
        b"\r\nGET / HTTP/1.1\r\nHost: a",
        b"GET / HTTP/1.1\nHost: a",
        b"GET / HTTP/1.1\r\nHost: a\nX: b",
        b"GET / HTTP/1.1\r\nHost: a\rX: b",
        b"GET / HTTP/1.1\r\nHost : a",
        b"GET / HTTP/1.1\r\n Host: a",
        b"GET / HTTP/1.1\r\nHost: a\r\n folded: b",
        b"GET / HTTP/1.1\r\nHost: a\r\nX: b\x00c",
        b"GET / HTTP/1.1\r\nHost: a\r\nno colon",
        b"GET / HTTP/1.1\r\nHost: a\r\n: no name",
        b"GET / HTTP/1.1\r\nHost: a\r\nHost: a",
        b"POST / HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 1",
        b"POST / HTTP/1.1\r\nOrigin: a\r\norigin: b",
        b"GET /a b HTTP/1.1\r\nHost: a",
        b"GET /\xc3\xa4 HTTP/1.1\r\nHost: a",
        b"GET //other.example/ HTTP/1.1\r\nHost: a",
        b"GET /panel/../api HTTP/1.1\r\nHost: a",
        b"GET /panel/%2e%2E/api HTTP/1.1\r\nHost: a",
        b"GET /panel%2Fapi HTTP/1.1\r\nHost: a",
        b"GET /panel\\api HTTP/1.1\r\nHost: a",
        b"GET /panel%5capi HTTP/1.1\r\nHost: a",
        b"GET /%00 HTTP/1.1\r\nHost: a",
        b"GET /%0d%0a HTTP/1.1\r\nHost: a",
        b"GET /%zz HTTP/1.1\r\nHost: a",
        b"GET /# HTTP/1.1\r\nHost: a",
        b"GET /" + b"a" * 5000 + b" HTTP/1.1\r\nHost: a",
        b"GET / HTTP/1.1" + b"\r\nX: y" * (MOST_HEADERS + 1),
    ],
)  # fmt: skip
def test_what_could_be_read_in_two_ways_is_refused(raw):
    with pytest.raises(RefusedError):
        read_request(raw)


@pytest.mark.parametrize(
    "method, headers",
    [
        ("POST", {"content-length": "5", "transfer-encoding": "chunked"}),
        ("POST", {"transfer-encoding": "chunked"}),
        ("POST", {"transfer-encoding": "identity"}),
        ("GET", {"transfer-encoding": "chunked"}),
        ("POST", {}),
        ("POST", {"content-length": "+5"}),
        ("POST", {"content-length": "5, 5"}),
        ("POST", {"content-length": "0x5"}),
        ("POST", {"content-length": "-1"}),
        ("POST", {"content-length": ""}),
        ("POST", {"content-length": "٥"}),
        ("POST", {"content-length": "9" * 13}),
        ("GET", {"content-length": "5"}),
        ("DELETE", {"content-length": "5"}),
    ],
)
def test_a_body_of_uncertain_length_is_refused(method, headers):
    with pytest.raises(RefusedError):
        body_length(Head(method, "/", tuple(headers.items())))


def test_a_get_without_a_length_has_no_body():
    assert body_length(Head("GET", "/", ())) == 0
    assert body_length(Head("GET", "/", (("content-length", "0"),))) == 0


def test_an_answer_is_read_and_a_strange_one_refused():
    assert read_answer(b"HTTP/1.1 200 OK\r\nA: b") == (200, (("a", "b"),))
    assert read_answer(b"HTTP/1.0 404")[0] == 404
    for raw in (b"", b"HTTP/1.1 20 OK", b"ICY 200 OK", b"HTTP/1.1 200 OK\nA: b"):
        with pytest.raises(RefusedError):
            read_answer(raw)


@pytest.mark.parametrize(
    "line",
    [
        b"X:" + b" " * 32000 + b"\x01",
        b"X:a" + b" " * 32000 + b"\x01",
        b"X:" + b"\ta" * 16000 + b"\x01",
        b"a" * 32000,
        b"X" + b":" * 32000 + b"\x01",
    ],
)
def test_a_long_line_is_refused_as_fast_as_a_short_one(line):
    began = time.perf_counter()
    with pytest.raises(RefusedError):
        read_request(b"GET / HTTP/1.1\r\n" + line)
    assert time.perf_counter() - began < 0.05
