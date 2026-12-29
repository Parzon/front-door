"""Passwords: which ones are good enough, and how one is kept. Only a scrypt hash ever leaves this module."""

import functools
import hashlib
import hmac
import secrets
import unicodedata
from importlib.resources import files

SHORTEST, LONGEST = 12, 200
FEWEST_DIFFERENT = 6
_N, _R, _P = 2**17, 8, 1  # 128 MiB and about a third of a second for each try, as OWASP recommends


def why_not(password: str, site: str) -> str | None:
    """Why `password` is not good enough, as a sentence for the owner, or None. `site` is the public name."""
    plain = _same(password).casefold()
    if len(plain) < SHORTEST:
        return f"It needs at least {SHORTEST} characters."
    if len(plain) > LONGEST:
        return f"It may have at most {LONGEST} characters."
    if len(set(plain)) < FEWEST_DIFFERENT:
        return "It has too few different characters."
    if plain in _common():
        return "Many people use this one. It would be tried first."
    left = plain
    for word in (part for part in site.split(".") if len(part) >= 4):
        left = left.replace(word, "")
    return "Leave out the name of this page." if len(left) < SHORTEST - 4 else None


def hash_of(password: str) -> bytes:
    """What is kept: the way it was made, a salt, and the scrypt hash."""
    salt = secrets.token_bytes(16)
    return b"$".join(
        (
            b"scrypt",
            b"%d" % _N,
            b"%d" % _R,
            b"%d" % _P,
            salt.hex().encode(),
            _scrypt(password, salt, _N, _R, _P).hex().encode(),
        )
    )


def is_right(password: str, kept: bytes | None) -> bool:
    """Whether `password` belongs to `kept`. Without a kept one, or for a password of impossible length, it takes as
    long and says no."""
    name, n, r, p, salt, wanted = (kept or _NOBODY).split(b"$")
    assert name == b"scrypt"
    possible = password if len(password) <= LONGEST else ""
    found = _scrypt(possible, bytes.fromhex(salt.decode()), int(n), int(r), int(p))
    same = hmac.compare_digest(found, bytes.fromhex(wanted.decode()))
    return same and kept is not None and possible == password


_NOBODY = b"scrypt$%d$%d$%d$%s$%s" % (_N, _R, _P, b"00" * 16, b"00" * 32)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    text = _same(password).encode("utf-8", errors="surrogatepass")
    return hashlib.scrypt(text, salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def _same(password: str) -> str:
    """The same characters typed on two keyboards can be different code points."""
    return unicodedata.normalize("NFKC", password)


@functools.cache
def _common() -> frozenset[str]:
    text = files("front_door").joinpath("common_passwords.txt").read_text("utf-8")
    return frozenset(text.split("\n"))
