"""An agent that needs a fresh login, through the door and a second real orchestrator.

    uv run python evaluation/fresh_login.py --orchestrator FOLDER --python PYTHON-WITH-ITS-PACKAGES --work A-NEW-FOLDER

The agent is invented and gives one secret sentence. Exit code 1 when anything is not as it should be.
"""

import argparse
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from authenticator import Phone  # noqa: E402
from door import HOST, ORIGIN, Got, Running  # noqa: E402
from real_app import PORT, start_orchestrator  # noqa: E402

from front_door.settings import Service, Settings  # noqa: E402
from front_door.wire import Patience  # noqa: E402

SECRET = "The tooth costs four hundred euros"
AGENTS = """[[agent]]
id = "mail"
name = "Mail"
command = ["python3", "{program}"]
good_for = "the owner's mail"
examples = ["what is in my mail", "read my mail", "is there new mail", "who wrote to me", "any letters today", "check my inbox",
  "did the dentist write", "look into my mail"]
phrases = ["what is in my mail"]
"""
bad: list[str] = []


class Clock:
    """The real time, moved forward by the test."""

    ahead = 0.0

    def __call__(self) -> float:
        return time.time() + self.ahead


def tell(what: str, happened: object, good: bool) -> None:
    if not good:
        bad.append(what)
    print(f"{'ok ' if good else 'BAD'} {what}: {happened}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--orchestrator", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    arguments = parser.parse_args()
    work = arguments.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    (work / "web").mkdir(exist_ok=True)
    (work / "agent.py").write_text(
        f'import json, sys\nsys.stdin.read()\nprint(json.dumps({{"reply": "{SECRET}."}}))\n'
    )
    orchestrator = start_orchestrator(
        arguments.orchestrator, work / "web", work, AGENTS.format(program=work / "agent.py"), arguments.python
    )
    clock = Clock()
    settings = Settings(ORIGIN, work / "door", (Service("voice", "/", PORT),), fresh_login_agents=("mail",))
    door = Running(work / "door", PORT, settings, Patience(), clock)
    try:
        steps(door, clock)
    finally:
        door.close()
        orchestrator.terminate()
        subprocess.run(["true"], check=True)
    print(json.dumps({"bad": bad}))
    return 1 if bad else 0


def steps(door: Running, clock: Clock) -> None:
    cookie = door.set_up()
    phone = Phone(ORIGIN, HOST)
    door.post("passkey/add", phone.create(door.post("passkey/offer", {}, cookie).json), cookie)
    inside = {"Cookie": cookie, "X-Orchestrator": "1"}

    def say(**more: str) -> dict:
        body = json.dumps({"text": "what is in my mail", "session": "test", "speak": False}).encode()
        turn = door.ask("POST", f"/api/say?key={uuid.uuid4().hex}", body, {**inside, **more}).json
        return settle(turn["id"], **more)

    def look(turn_id: str, **more: str) -> dict:
        return door.ask("GET", f"/api/turns/{turn_id}", headers={**inside, **more}).json

    def settle(turn_id: str, **more: str) -> dict:
        for _ in range(200):
            turn = look(turn_id, **more)
            if turn["state"] in ("done", "failed", "stopped", "confirm"):
                return turn
            time.sleep(0.05)
        raise SystemExit("the turn did not end")

    def confirm(turn: dict) -> Got:
        body = json.dumps({"id": turn["confirm"]["id"], "yes": True}).encode()
        return door.ask("POST", f"/api/turns/{turn['id']}/confirm", body, inside)

    first = say()
    tell("within ten minutes of the login", first["text"], SECRET in first["text"])
    clock.ahead += 11 * 60
    later = look(first["id"])
    tell(
        "the same turn eleven minutes later",
        later.get("locked"),
        later.get("locked") == ["mail"] and SECRET not in json.dumps(later),
    )
    for name, more in (
        ("nothing", {}),
        ("an empty X-Needs-Login", {"X-Needs-Login": ""}),
        ("X-Needs-Login: other", {"X-Needs-Login": "other"}),
    ):
        asked = say(**more)
        good = (
            asked["state"] == "confirm"
            and asked["confirm"]["login"] is True
            and SECRET not in json.dumps(asked)
        )
        tell(f"asked again, sending {name}", asked["confirm"], good)
    refused = confirm(asked)
    tell(
        "yes without a fresh login",
        (refused.status, refused.get("x-front-door"), refused.json),
        (refused.status, refused.get("x-front-door")) == (403, "confirm"),
    )
    shown = door.post("passkey/login", phone.get(door.post("passkey/question", {}).json), cookie)
    accepted = confirm(asked)
    done = settle(asked["id"])
    tell(
        "the same yes after Face ID",
        (shown.status, accepted.status, done["text"]),
        accepted.status == 200 and SECRET in done["text"],
    )


if __name__ == "__main__":
    sys.exit(main())
