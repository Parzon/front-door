"""The door's own pages and files. Read once; a request can only name what is in these lists."""

from dataclasses import dataclass
from importlib.resources import files

POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; "
    "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
HOME = "/front-door/"
_JS, _CSS, _PNG = "text/javascript; charset=utf-8", "text/css; charset=utf-8", "image/png"
_OPEN = {
    "/front-door/login.js": ("login.js", _JS),
    "/front-door/ask.js": ("ask.js", _JS),
    "/front-door/globe.js": ("globe.js", _JS),
    "/front-door/confirm.js": ("confirm.js", _JS),
    "/front-door/door.css": ("door.css", _CSS),
    "/front-door/confirm.css": ("confirm.css", _CSS),
    "/front-door/B612-400.woff2": ("B612-400.woff2", "font/woff2"),
    "/app.webmanifest": ("app.webmanifest", "application/manifest+json; charset=utf-8"),
    "/icons/icon-180.png": ("icon-180.png", _PNG),
    "/icons/icon-192.png": ("icon-192.png", _PNG),
    "/icons/icon-512.png": ("icon-512.png", _PNG),
    "/apple-touch-icon.png": ("icon-180.png", _PNG),
}
_INSIDE = {
    HOME: ("devices.html", "text/html; charset=utf-8"),
    "/front-door/devices.js": ("devices.js", _JS),
}


@dataclass(frozen=True)
class Page:
    """A file as it is sent."""

    content_type: str
    body: bytes


def _read(name: str, content_type: str) -> Page:
    return Page(content_type, files("front_door").joinpath("web", name).read_bytes())


OPEN = {path: _read(*what) for path, what in _OPEN.items()}
"""For everybody: what the login page needs, and what a phone needs for its home screen."""

INSIDE = {path: _read(*what) for path, what in _INSIDE.items()}
"""Only with a session."""

LOGIN = _read("login.html", "text/html; charset=utf-8")
"""What a stranger gets at every address."""
