import pytest

from front_door.head import Head, RefusedError
from front_door.visitor import key_of, name_of, visitor_of


def visitor(value, header="cf-connecting-ip"):
    return visitor_of(Head("GET", "/", (("cf-connecting-ip", value),)), header)


def test_an_ipv4_address_counts_for_itself_and_ipv6_by_its_network():
    assert visitor("203.0.113.7") == "203.0.113.7"
    assert visitor("2001:db8:1:2:3:4:5:6") == visitor("2001:db8:1:2::1") == "2001:db8:1:2::/64"
    assert visitor("2001:db8:1:3::1") != visitor("2001:db8:1:2::1")
    assert visitor("::ffff:203.0.113.7") == "203.0.113.7"


def test_the_last_one_of_a_list_was_written_by_the_program_in_front():
    head = Head("GET", "/", (("x-forwarded-for", "1.1.1.1, 203.0.113.7"),))
    assert visitor_of(head, "x-forwarded-for") == "203.0.113.7"


@pytest.mark.parametrize(
    "value", ["", "unknown", "1.2.3", "203.0.113.7:80", "fe80::1%eth0", "' OR 1", "203.0.113.7,"]
)
def test_without_a_readable_address_nobody_passes(value):
    with pytest.raises(RefusedError):
        visitor(value)


def test_none_or_two_headers_are_not_guessed():
    with pytest.raises(RefusedError):
        visitor_of(Head("GET", "/", ()), "cf-connecting-ip")
    with pytest.raises(RefusedError):
        visitor_of(
            Head("GET", "/", (("cf-connecting-ip", "1.1.1.1"), ("cf-connecting-ip", "1.1.1.2"))),
            "cf-connecting-ip",
        )


def test_what_a_person_types_means_the_same():
    assert key_of(" 203.0.113.7 ") == "203.0.113.7"
    assert key_of("2001:db8:1:2::/64") == key_of("2001:db8:1:2::9") == "2001:db8:1:2::/64"
    with pytest.raises(ValueError):
        key_of("somebody")


def test_the_name_behind_tailscale_on_a_socket():
    def name(host, forwarded, header="x-forwarded-for", on_socket=True):
        return name_of(Head("GET", "/", (("host", host), ("x-forwarded-host", forwarded))), header, on_socket)

    assert name("localhost", "Box.tail.ts.net:8443") == "box.tail.ts.net:8443"
    assert name("agent.example.org", "evil.example") == "agent.example.org"
    assert name("evil.example", "agent.example.org") == "evil.example", "only for localhost"
    assert name("localhost", "agent.example.org", on_socket=False) == "localhost", (
        "a browser can reach a port"
    )
    assert name("localhost", "agent.example.org", header="cf-connecting-ip") == "localhost"
    assert name_of(Head("GET", "/", (("host", "localhost"),)), "x-forwarded-for", True) == ""
    twice = Head("GET", "/", (("host", "localhost"), ("x-forwarded-host", "a"), ("x-forwarded-host", "b")))
    assert name_of(twice, "x-forwarded-for", True) == ""
