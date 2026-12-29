"""The one person who may come in: the hash of the password, the code for the set-up, the secret of this door."""

import hashlib
import hmac
import secrets

from front_door.store import Store

CODE_SECONDS = 30 * 60


class CodeError(Exception):
    """This code is wrong, was used, or is too old."""


class Owner:
    """The table `owner`."""

    def __init__(self, store: Store) -> None:
        self._store = store

    @property
    def is_set_up(self) -> bool:
        """Whether there is a password."""
        return self.password_hash() is not None

    def password_hash(self) -> bytes | None:
        """The hash of the password, None before the set-up."""
        return self._get("password")

    def begin_set_up(self, now: float) -> str:
        """Make the code for the set-up; an older one stops working. Only its hash is kept."""
        code = secrets.token_urlsafe(32)
        with self._store.change():
            self._put("code", _digest(code))
            self._put("code_until", str(now + CODE_SECONDS).encode())
        return code

    def set_up(self, code: str, password_hash: bytes, now: float) -> None:
        """Use up the code and keep the hash, in one step. Raises CodeError."""
        with self._store.change() as database:
            self.check_code(code, now)
            database.execute("DELETE FROM owner WHERE name IN ('code', 'code_until')")
            self._put("password", password_hash)

    def check_code(self, code: str, now: float) -> None:
        """Raises CodeError unless `code` may be used now."""
        kept, until = self._get("code") or b"", float(self._get("code_until") or 0)
        if not hmac.compare_digest(_digest(code), kept) or now >= until:
            raise CodeError("This address does not count any more. Run front-door setup again.")

    def forget_password(self) -> None:
        """After this only a new set-up opens the door."""
        with self._store.change() as database:
            database.execute("DELETE FROM owner WHERE name = 'password'")

    def secret(self) -> bytes:
        """The key with which this door signs its questions to passkeys. Made at the first use."""
        return self._made_once("secret", 32)

    def handle(self) -> bytes:
        """The owner's name for passkeys: random, because it must say nothing."""
        return self._made_once("handle", 32)

    def name(self) -> str:
        """The public name that sessions and passkeys belong to, "" at first."""
        return (self._get("name") or b"").decode()

    def set_name(self, name: str) -> None:
        """Remember the public name."""
        self._put("name", name.encode())

    def _made_once(self, name: str, size: int) -> bytes:
        with self._store.change():
            value = self._get(name)
            if value is None:
                value = secrets.token_bytes(size)
                self._put(name, value)
        return value

    def _get(self, name: str) -> bytes | None:
        row = self._store.database.execute("SELECT value FROM owner WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def _put(self, name: str, value: bytes) -> None:
        with self._store.change() as database:
            database.execute(
                "INSERT INTO owner VALUES (?, ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                (name, value),
            )


def _digest(code: str) -> bytes:
    return hashlib.sha256(code.encode("utf-8", errors="replace")).digest()
