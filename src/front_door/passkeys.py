"""Passkeys: Face ID, Touch ID and what other devices call it. The checking of signatures is Yubico's `fido2`."""

import hashlib
import hmac
import secrets
import struct
from collections.abc import Mapping
from typing import Any

from fido2.server import Fido2Server, reject_cross_origin
from fido2.utils import websafe_encode
from fido2.webauthn import (
    AttestedCredentialData,
    AuthenticationResponse,
    AuthenticatorAttachment,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntity,
    RegistrationResponse,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from front_door.store import Store

QUESTION_SECONDS = 5 * 60
MOST_PASSKEYS = 20
_WRONG = (
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    IndexError,
    struct.error,
    OverflowError,
    RecursionError,
)
"""What the library raises for an answer that is broken or false; every one means no."""


class PasskeyError(Exception):
    """This key does not open the door."""


class Passkeys:
    """The tables `passkeys` and `used_challenges`.

    A question to a device carries its own time and signature, so strangers who ask for thousands of them cost no
    memory and push nobody else's out. An answer that was right is remembered until its question is too old, so it
    counts once.
    """

    def __init__(self, store: Store, origin: str, name: str, secret: bytes, handle: bytes) -> None:
        self._store, self._secret, self._handle = store, secret, handle
        self._server = Fido2Server(
            PublicKeyCredentialRpEntity(id=name, name=name),
            verify_origin=lambda given: given == origin,
            timeout=QUESTION_SECONDS * 1000,
            verify_top_origin=reject_cross_origin,
        )

    def question_for_login(self, now: float) -> dict[str, Any]:
        """What the page hands to `navigator.credentials.get`. The same for everybody: it names no key."""
        options, _ = self._server.authenticate_begin(
            user_verification=UserVerificationRequirement.REQUIRED, challenge=self._challenge("login", now)
        )
        return dict(options.public_key)

    def check_login(self, answer: Any, now: float) -> None:
        """Whether a device that is known here has signed one of our questions after seeing its owner. Uses the
        question up. Raises PasskeyError."""
        try:
            given = AuthenticationResponse.from_dict(answer)
            challenge = given.response.client_data.challenge
            until = self._check_challenge(challenge, "login", now)
            with self._store.change() as database:
                row = database.execute(
                    "SELECT credential, counter FROM passkeys WHERE id = ?", (given.raw_id,)
                ).fetchone()
                known = [AttestedCredentialData(row[0])] if row else []
                self._server.authenticate_complete(_state(challenge), known, given)
                counter = given.response.authenticator_data.counter
                if (counter or row[1]) and counter <= row[1]:
                    raise PasskeyError("this key seems to exist twice")
                database.execute("DELETE FROM used_challenges WHERE until <= ?", (now,))
                if not database.execute(
                    "INSERT OR IGNORE INTO used_challenges VALUES (?, ?)", (challenge, until)
                ).rowcount:
                    raise PasskeyError("this answer was used already")
                database.execute("UPDATE passkeys SET counter = ? WHERE id = ?", (counter, given.raw_id))
        except _WRONG as error:
            raise PasskeyError("this key does not fit") from error

    def question_for_adding(self, session_id: int, now: float) -> dict[str, Any]:
        """What the page hands to `navigator.credentials.create`: a key of this device itself, which looks at its
        owner each time."""
        rows = self._store.database.execute("SELECT credential FROM passkeys").fetchall()
        options, _ = self._server.register_begin(
            PublicKeyCredentialUserEntity(id=self._handle, name="owner", display_name="Owner"),
            credentials=[AttestedCredentialData(credential) for (credential,) in rows],
            resident_key_requirement=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            challenge=self._challenge(f"add {session_id}", now),
        )
        return dict(options.public_key)

    def add(self, answer: Any, session_id: int, device: str, now: float) -> None:
        """Keep the key that a device has made. Raises PasskeyError."""
        try:
            challenge = _challenge_in(answer)
            self._check_challenge(challenge, f"add {session_id}", now)
            made = self._server.register_complete(_state(challenge), answer)
        except _WRONG as error:
            raise PasskeyError("this key cannot be used") from error
        key = made.credential_data
        assert key is not None  # register_complete has checked it
        with self._store.change() as database:
            if self.count() >= MOST_PASSKEYS:
                raise PasskeyError("there are too many keys")
            database.execute(
                "INSERT OR IGNORE INTO passkeys VALUES (?, ?, ?, ?, ?)",
                (key.credential_id, bytes(key), made.counter, device, now),
            )

    def count(self) -> int:
        """How many keys open this door."""
        return int(self._store.database.execute("SELECT count(*) FROM passkeys").fetchone()[0])

    def _challenge(self, purpose: str, now: float) -> bytes:
        plain = struct.pack(">d", now + QUESTION_SECONDS) + secrets.token_bytes(16)
        return plain + self._sign(purpose, plain)

    def _check_challenge(self, challenge: bytes, purpose: str, now: float) -> float:
        plain, signature = challenge[:24], challenge[24:]
        if not hmac.compare_digest(self._sign(purpose, plain), signature):
            raise PasskeyError("this was not our question")
        until = float(struct.unpack(">d", plain[:8])[0])
        if now >= until:
            raise PasskeyError("this question is too old")
        return until

    def _sign(self, purpose: str, plain: bytes) -> bytes:
        return hmac.digest(self._secret, purpose.encode() + b"\0" + plain, hashlib.sha256)


def forget_passkeys(store: Store) -> None:
    """Take all keys away: a new set-up, or a new name, to which the old ones do not belong."""
    with store.change() as database:
        database.execute("DELETE FROM passkeys")


def _challenge_in(answer: Mapping[str, Any]) -> bytes:
    return RegistrationResponse.from_dict(answer).response.client_data.challenge


def _state(challenge: bytes) -> dict[str, Any]:
    """The library compares the question with this. Whether it was ours, `_check_challenge` has looked at already."""
    return {"challenge": websafe_encode(challenge), "user_verification": UserVerificationRequirement.REQUIRED}
