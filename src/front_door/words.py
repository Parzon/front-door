"""The state of the door in simple words: for the command line, and to be spoken by a voice."""

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from front_door.record import KINDS, Event
from front_door.sessions import Session
from front_door.tries import Blocked

DAY = 24 * 3600
LOGINS = ("login-password", "login-passkey")
FAILURES = ("wrong-password", "wrong-passkey", "set-up-refused")


@dataclass(frozen=True)
class State:
    """Everything the words are made from: `came` is who came in and what was changed, `tried` what strangers did, both
    with the newest first. `answers` is None when nobody has asked the service."""

    now: float
    is_set_up: bool
    keys: int
    sessions: list[Session]
    blocked: list[Blocked]
    closed_until: float | None
    came: list[Event]
    tried: list[Event]
    answers: bool | None = None


def status(state: State, zone: ZoneInfo) -> str:
    """Several lines for a terminal."""
    lines = []
    if state.answers is not None:
        lines.append(
            "The door answers." if state.answers else "THE DOOR DOES NOT ANSWER: is the service running?"
        )
    if not state.is_set_up:
        lines.append("There is no password yet. Run: front-door setup")
    lines.append(
        f"{_count(state.keys, 'key')} (Face ID or fingerprint), {_count(len(state.sessions), 'device')} logged in:"
    )
    lines += [
        f"  {one.device}, since {_at(one.created_at, zone)}, last used {_at(one.used_at, zone)}"
        for one in state.sessions
    ]
    if state.closed_until:
        lines.append(
            f"Passwords are closed for everybody until {_at(state.closed_until, zone)}. Face ID still works."
        )
    lines += [f"Blocked until {_at(one.until, zone)}: {one.address}" for one in state.blocked]
    lines.append(_failures(state, "In the last 24 hours", state.now - DAY))
    for title, events in (
        ("Who came in, and what was changed:", state.came),
        ("What strangers did:", state.tried),
    ):
        lines += [title, *([f"  {line(event, zone)}" for event in events[:8]] or ["  nothing"])]
    return "\n".join(lines)


def line(event: Event, zone: ZoneInfo) -> str:
    """One line of the record."""
    where = ", ".join(part for part in (event.device, event.address) if part)
    times = f", {event.times} times" if event.times > 1 else ""
    return f"{_at(event.at, zone)}  {KINDS[event.kind]}{f' ({where})' if where else ''}{times}"


def spoken(request: str, state: State, zone: ZoneInfo) -> tuple[str, str]:
    """An answer to be heard, and one to be read, for what the owner asked."""
    words = request.lower()
    if any(word in words for word in ("device", "session", "who is", "logged in", "who's")):
        return _devices(state), "\n".join(
            f"- {one.device}, since {_at(one.created_at, zone)}" for one in state.sessions
        )
    days = 7 if "week" in words else 1
    since = state.now - days * DAY
    period = "In the last seven days" if days == 7 else "In the last 24 hours"
    reply = _failures(state, period, since)
    if state.closed_until:
        reply += " Passwords are closed for a while. Face ID still works."
    elif state.blocked:
        reply += f" {_count(len(state.blocked), 'address', 'addresses')} {'is' if len(state.blocked) == 1 else 'are'} blocked."
    logins = [event for event in state.came if event.kind in LOGINS and event.at >= since]
    if logins:
        reply += f" The last login was from {_article(logins[0].device)}, {_ago(state.now - logins[0].at)}."
    return reply, "\n".join(
        f"- {line(event, zone)}" for event in [*state.came[:5], *state.tried[:10]] if event.at >= since
    )


def _devices(state: State) -> str:
    if not state.sessions:
        return "No device is logged in."
    names = [one.device for one in state.sessions]
    return f"{_count(len(names), 'device')} logged in: {'; '.join(names[:5])}."


def _failures(state: State, period: str, since: float) -> str:
    failed = [event for event in state.tried if event.at >= since and event.kind in FAILURES]
    if not failed:
        return f"{period} nobody tried to get in."
    tries = _count(sum(event.times for event in failed), "wrong try", "wrong tries")
    first = {event.address: event.at for event in failed}  # the oldest comes last
    later = [
        event
        for event in state.came
        if event.kind in LOGINS and event.at >= first.get(event.address, state.now + 1)
    ]
    who = "One of them" if len(first) > 1 else "The same address"
    result = (
        f"{who} logged in afterwards. Was that you?" if later else "Nobody logged in from there afterwards."
    )
    return f"{period} there {'was' if tries.startswith('1 ') else 'were'} {tries} from {_count(len(first), 'address', 'addresses')}. {result}"


def _count(number: int, one: str, many: str = "") -> str:
    return f"{number or 'No'} {one if number == 1 else many or one + 's'}"


def _article(device: str) -> str:
    return f"{'an' if device[:1] in 'AEIOUaeiou' else 'a'} {device.partition(',')[0]}"


def _ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 2:
        return "just now"
    if minutes < 120:
        return f"{minutes} minutes ago"
    return f"{minutes // 60} hours ago" if minutes < 48 * 60 else f"{minutes // 1440} days ago"


def _at(seconds: float, zone: ZoneInfo) -> str:
    return datetime.fromtimestamp(seconds, zone).strftime("%-d %b %H:%M")
