"""Whose request is this? The address of the visitor as limits and blocks count it."""

import ipaddress

from front_door.head import Head, RefusedError


def visitor_of(head: Head, header: str) -> str:
    """The address in `header`: an IPv4 address, or the /64 network of an IPv6 one, which is what one line has.

    It is believed only because the port is on 127.0.0.1, so that the program in front (cloudflared, Tailscale, a
    relay) is the only one who can write it. Each of those writes the visitor last when there is a list. Raises
    RefusedError without a readable one: a limit that cannot count must not let anybody pass.
    """
    value = (head.get(header) or "").rpartition(",")[2].strip()
    try:
        address = ipaddress.ip_address(value)
    except ValueError as error:
        raise RefusedError(400, "this request did not come the usual way") from error
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    if address.scope_id is not None:
        raise RefusedError(400, "this request did not come the usual way")
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.ip_network((int(address), 64), strict=False))


def name_of(head: Head, header: str, on_socket: bool) -> str:
    """The public name that was asked for, in lower case.

    Tailscale calls a program behind a Unix socket "localhost" and writes the real name into X-Forwarded-Host, over
    whatever a visitor sent there. That is believed only on the socket, which no browser can reach.
    """
    host = (head.get("host") or "").lower()
    if on_socket and host == "localhost" and header == "x-forwarded-for":
        return (head.get("x-forwarded-host") or "").lower()
    return host


def key_of(text: str) -> str:
    """The same for an address that a person typed. Raises ValueError."""
    network = ipaddress.ip_network(text.strip(), strict=False)
    if network.version == 6:
        return str(ipaddress.ip_network((int(network.network_address), 64), strict=False))
    return str(network.network_address)
