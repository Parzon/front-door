"""Drive a real Chrome over its debugging pipe with the standard library only. The same tool as in orchestrator-app."""

import base64
import fcntl
import json
import os
import select
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

PROGRAM = next(
    (
        path
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
        if (path := shutil.which(name))
    ),
    None,
)


class Chrome:
    """One browser with one page and, if wanted, a passkey device that looks at its owner."""

    def __init__(self, flags: list[str], looks: bool = True) -> None:
        assert PROGRAM
        read_theirs, self._write = os.pipe()
        self._read, write_theirs = os.pipe()
        always = [
            "--headless=new", "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check", "--disable-sync",
            "--password-store=basic", "--disable-background-networking", "--disable-component-update", "--mute-audio",
            "--use-angle=swiftshader", "--enable-unsafe-swiftshader", f"--user-data-dir={tempfile.mkdtemp(prefix='front-door-chrome-')}",
        ]  # fmt: skip

        def connect() -> None:
            far = [fcntl.fcntl(one, fcntl.F_DUPFD, 100) for one in (read_theirs, write_theirs)]
            os.dup2(far[0], 3)  # away first: either of them could be 3 or 4 itself
            os.dup2(far[1], 4)

        self._process = subprocess.Popen(
            [PROGRAM, *always, *flags, "about:blank"], preexec_fn=connect, close_fds=False,
            env={**os.environ, "CUDA_VISIBLE_DEVICES": ""}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        os.close(read_theirs)
        os.close(write_theirs)
        self._buffer, self._number, self._session = b"", 0, None
        self.problems: list[str] = []
        self.answers: list[tuple[int, str]] = []
        target = next(t for t in self.call("Target.getTargets")["targetInfos"] if t["type"] == "page")
        self._session = self.call("Target.attachToTarget", targetId=target["targetId"], flatten=True)[
            "sessionId"
        ]
        for domain in ("Page", "Runtime", "Network", "Log"):
            self.call(f"{domain}.enable")
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        self.call(
            "Emulation.setDeviceMetricsOverride", width=393, height=852, deviceScaleFactor=2, mobile=True
        )
        if looks:
            self.add_authenticator()

    def add_authenticator(self) -> str:
        """Give the device Face ID, which always recognises the owner."""
        self.call("WebAuthn.enable", enableUI=False)
        options = {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
            "isUserVerified": True, "automaticPresenceSimulation": True,
        }  # fmt: skip
        self.face = self.call("WebAuthn.addVirtualAuthenticator", options=options)["authenticatorId"]
        return self.face

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        self._number += 1
        session = {"sessionId": self._session} if self._session else {}
        os.write(
            self._write,
            json.dumps({"id": self._number, "method": method, "params": params, **session}).encode() + b"\0",
        )
        while True:
            answer = self._next()
            if answer.get("id") == self._number:
                if "error" in answer:
                    raise RuntimeError(f"{method}: {answer['error']}")
                return answer["result"]
            self._note(answer)

    def _next(self) -> dict[str, Any]:
        while b"\0" not in self._buffer:
            if not select.select([self._read], [], [], 60)[0]:
                raise RuntimeError("Chrome has not answered for a minute")
            piece = os.read(self._read, 1 << 20)
            if not piece:
                raise RuntimeError("Chrome has ended")
            self._buffer += piece
        line, self._buffer = self._buffer.split(b"\0", 1)
        return json.loads(line)

    def _note(self, event: dict[str, Any]) -> None:
        params = event.get("params", {})
        if event.get("method") == "Runtime.exceptionThrown":
            details = params["exceptionDetails"]
            self.problems.append(details.get("exception", {}).get("description") or details["text"])
        if (
            event.get("method") == "Log.entryAdded"
            and params["entry"]["level"] == "error"
            and params["entry"]["source"] != "network"
        ):
            self.problems.append(params["entry"]["text"])
        if event.get("method") == "Network.responseReceived":
            self.answers.append((params["response"]["status"], params["response"]["url"]))

    def open(self, address: str) -> None:
        self.call("Page.navigate", url=address)

    def run(self, code: str) -> Any:
        result = self.call(
            "Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True, userGesture=True
        )
        if "exceptionDetails" in result:
            raise RuntimeError(
                result["exceptionDetails"].get("exception", {}).get("description")
                or str(result["exceptionDetails"])
            )
        return result["result"].get("value")

    def until(self, code: str, seconds: float = 15) -> Any:
        """Wait until the expression is true, and return it."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                value = self.run(code)
            except RuntimeError as error:
                if "has ended" in str(error):
                    raise
                value = None
            if value:
                return value
            time.sleep(0.05)
        raise AssertionError(
            f"did not happen in {seconds} s: {code}\n--- on the screen:\n{self.run('document.body.innerText')}\n--- {self.problems}"
        )

    def click(self, selector: str) -> None:
        """A real click in the middle of what is seen."""
        self.until(
            f"(() => {{ const e = {selector}; return e && !e.disabled && e.getBoundingClientRect().width > 0; }})()"
        )
        x, y = self.run(
            f"(() => {{ const e = {selector}; e.scrollIntoView({{block: 'center'}}); const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }})()"
        )
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def type(self, selector: str, text: str) -> None:
        self.click(selector)
        self.call("Input.insertText", text=text)

    def picture(self, file: Path) -> None:
        file.write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"]))

    def close(self) -> None:
        self._process.terminate()
        self._process.wait(10)
        os.close(self._read)
        os.close(self._write)
