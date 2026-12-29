"""The settings: one TOML file, read once at the start. The public name stands only here."""

import os
import re
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_FILE = Path("~/.config/front-door/settings.toml")
VISITOR_HEADERS = ("cf-connecting-ip", "x-forwarded-for")
_ORIGIN_LINE = re.compile(r'^origin\s*=\s*"[^"\n]*"', re.MULTILINE)


class SettingsError(Exception):
    """The settings cannot be used; the message says why."""


@dataclass(frozen=True)
class Service:
    """One program behind the door: everything under `path` goes to 127.0.0.1:`port`, without `path`."""

    name: str
    path: str
    port: int
    changes_need_fresh_login: bool = False


@dataclass(frozen=True)
class Settings:
    """See settings.example.toml for what each one means."""

    origin: str
    data: Path
    services: tuple[Service, ...]
    port: int | None = None
    visitor_header: str = "cf-connecting-ip"
    zone: ZoneInfo = ZoneInfo("UTC")
    fresh_login_agents: tuple[str, ...] = ()

    @property
    def socket(self) -> Path:
        """Where the door answers when there is no `port`."""
        return self.data / "door.sock"

    @property
    def host(self) -> str:
        """What the Host header of every request must be."""
        return urlsplit(self.origin).netloc

    @property
    def name(self) -> str:
        """The public name without a port. Passkeys belong to it."""
        return urlsplit(self.origin).hostname or ""


def read_settings(file: Path) -> Settings:
    """The settings in `file`. Raises SettingsError for anything unknown, missing or wrong."""
    try:
        values = tomllib.loads(file.expanduser().read_text("utf-8"))
    except OSError as error:
        raise SettingsError(f"{file} cannot be read: {error.strerror}") from error
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise SettingsError(f"{file} is not TOML: {error}") from error
    try:
        return _settings(values)
    except SettingsError as error:
        raise SettingsError(f"{file}: {error}") from error


def check_origin(text: str) -> str:
    """`text` as an origin: "https://name", in lower case. Raises SettingsError.

    Plain http is taken for localhost only, where browsers treat it as safe: for tests.
    """
    split = urlsplit(text.strip().rstrip("/").lower())
    name = split.hostname or ""
    is_local = split.scheme == "http" and name == "localhost"
    is_plain = not (split.path or split.query or split.fragment or split.username is not None)
    if not (is_plain and (split.scheme == "https" or is_local) and re.fullmatch(r"[a-z0-9.-]+", name)):
        raise SettingsError(f'the origin must look like "https://agent.example.org", not {text!r}')
    return f"{split.scheme}://{split.netloc}"


def write_origin(file: Path, origin: str) -> None:
    """Change only the origin in `file`, in one step that a power cut cannot leave half done."""
    file = file.expanduser().resolve()
    text, count = _ORIGIN_LINE.subn(f'origin = "{check_origin(origin)}"', file.read_text("utf-8"))
    if count != 1:
        raise SettingsError(f"{file} must have exactly one line that begins with origin =")
    handle, name = tempfile.mkstemp(dir=file.parent, prefix=f".{file.name}.")
    with os.fdopen(handle, "w", encoding="utf-8") as new:
        new.write(text)
        new.flush()
        os.fsync(new.fileno())
    Path(name).chmod(file.stat().st_mode & 0o777)
    Path(name).replace(file)


def _settings(values: dict[str, Any]) -> Settings:
    known = {"origin", "port", "data", "time_zone", "visitor_header", "fresh_login_agents", "service"}
    if unknown := set(values) - known:
        raise SettingsError(f"unknown: {', '.join(sorted(unknown))}")
    services = tuple(_service(one) for one in _of(values, "service", list, []))
    paths = [service.path for service in services]
    if "/" not in paths or len(set(paths)) < len(paths):
        raise SettingsError('there must be one [[service]] with path = "/", and no path twice')
    header = _of(values, "visitor_header", str, VISITOR_HEADERS[0]).lower()
    if header not in VISITOR_HEADERS:
        raise SettingsError(f"visitor_header must be one of {', '.join(VISITOR_HEADERS)}")
    agents = tuple(_of(values, "fresh_login_agents", list, []))
    if not all(isinstance(agent, str) and re.fullmatch(r"[a-z0-9_-]{1,40}", agent) for agent in agents):
        raise SettingsError("fresh_login_agents must be a list of agent ids")
    try:
        zone = ZoneInfo(_of(values, "time_zone", str, "UTC"))
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise SettingsError("time_zone must look like Asia/Kolkata") from error
    return Settings(
        origin=check_origin(_of(values, "origin", str, "")),
        data=Path(_of(values, "data", str, "~/.local/share/front-door")).expanduser(),
        services=tuple(sorted(services, key=lambda service: -len(service.path))),
        port=_port(values, 0) if "port" in values else None,
        visitor_header=header,
        zone=zone,
        fresh_login_agents=agents,
    )


def _service(values: Any) -> Service:
    if not isinstance(values, dict) or set(values) - {"name", "path", "port", "changes_need_fresh_login"}:
        raise SettingsError("a [[service]] has name, path, port and changes_need_fresh_login")
    name, path = _of(values, "name", str, ""), _of(values, "path", str, "")
    if not re.fullmatch(r"[a-z]{1,20}", name):
        raise SettingsError("the name of a [[service]] must be 1 to 20 small letters")
    if not re.fullmatch(r"/|/[a-z0-9-]{1,40}/", path) or path == "/front-door/":
        raise SettingsError('the path of a [[service]] must be "/" or look like "/panel/"')
    return Service(name, path, _port(values, 0), _of(values, "changes_need_fresh_login", bool, False))


def _port(values: dict[str, Any], default: int) -> int:
    port = _of(values, "port", int, default)
    if not 0 < port < 65536:
        raise SettingsError("a port must be a number from 1 to 65535")
    return port


def _of[T](values: dict[str, Any], key: str, kind: type[T], default: T) -> T:
    value = values.get(key, default)
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise SettingsError(f"{key} has the wrong type")
    return value
