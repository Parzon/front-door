"""The real app and a second real orchestrator behind the door, in Chrome, spoken to with a sound file.

    uv run python evaluation/real_app.py --app FOLDER-OF-orchestrator-app --orchestrator ~/apps/orchestrator/current \\
        --work A-NEW-FOLDER [--delay-ms 100]

Needs Chrome and the speech service on 127.0.0.1:9961. It uses its own data and ports and nothing of the live service.
Prints one line of JSON for each step.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from chrome import Chrome  # noqa: E402
from door import HOST, ORIGIN, PASSWORD, Running  # noqa: E402
from edge import Edge  # noqa: E402

from front_door.settings import Service, Settings  # noqa: E402
from front_door.wire import Patience  # noqa: E402

with socket.create_server(("127.0.0.1", 0)) as free:
    PORT = free.getsockname()[1]
TALK = "orchestratorApp.talk"
AGENTS = """[[agent]]
id = "server"
name = "Server"
command = ["python3", "-m", "orchestrator.house.server"]
good_for = "this computer itself: what runs or failed"
examples = ["is the server okay", "how hot is the graphics card", "did anything fail last night", "how full is the disk",
  "what runs now", "is everything running", "how much memory is free", "did the backup work"]
phrases = ["is the server (okay|ok)"]
"""


def report(step: str, **values: object) -> None:
    print(json.dumps({"step": step, **values}), flush=True)


def with_silence(speech: Path, file: Path) -> Path:
    """The same speech with 20 seconds of silence after it: a microphone does not end with the words."""
    with wave.open(str(speech)) as given, wave.open(str(file), "wb") as made:
        made.setparams(given.getparams())
        made.writeframes(given.readframes(given.getnframes()) + bytes(given.getframerate() * 40))
    return file


def start_orchestrator(
    source: Path, web: Path, work: Path, agents: str = AGENTS, python: Path | None = None
) -> subprocess.Popen[bytes]:
    """The real one, with one agent, on a port of its own. `python` is one that has its packages."""
    (work / "agents.toml").write_text(agents)
    (work / "settings.toml").write_text(
        f'port = {PORT}\nagents = "agents.toml"\nweb = "{web}"\ndata = "{work / "orchestrator"}"\nmeaning = "~/local-ai/models-cpu/embeddings/bge-small-en-v1.5"\n'
    )
    python = python or source / ".venv/bin/python"
    environment = {
        **os.environ,
        "PYTHONPATH": str(source / "src"),
        "CUDA_VISIBLE_DEVICES": "",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    call = [str(python), "-m", "orchestrator", "serve", "--config", str(work / "settings.toml")]
    process = subprocess.Popen(
        call, env=environment, stdout=(work / "orchestrator.log").open("w"), stderr=subprocess.STDOUT
    )
    for _ in range(300):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2):
                return process
        except OSError:
            time.sleep(0.1)
    raise SystemExit("the orchestrator did not start")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--orchestrator", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--speech", default="tests/speech/today.wav")
    arguments = parser.parse_args()
    work = arguments.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    orchestrator = start_orchestrator(arguments.orchestrator, arguments.app.resolve() / "web", work)
    settings = Settings(ORIGIN, work / "door", (Service("voice", "/", PORT),))
    door = Running(work / "door", PORT, settings, Patience())
    edge = Edge([HOST], door.port, work)
    sound = with_silence(arguments.app.resolve() / arguments.speech, work / "microphone.wav")
    flags = [
        "--use-fake-device-for-media-stream",
        "--use-fake-ui-for-media-stream",
        f"--use-file-for-fake-audio-capture={sound}%noloop",
    ]
    chrome = Chrome([*edge.flags, *flags])
    try:
        run(chrome, door, work)
    finally:
        report("problems in the console", problems=chrome.problems)
        chrome.close()
        edge.close()
        door.close()
        orchestrator.terminate()


def run(chrome: Chrome, door: Running, work: Path) -> None:
    house = door.house()
    code = house.begin_set_up(door.clock())
    house.close()
    chrome.open(f"{ORIGIN}/#set-up={code}")
    chrome.type("document.getElementById('new')", PASSWORD)
    chrome.picture(work / "1-set-up.png")
    chrome.type("document.getElementById('again')", PASSWORD)
    chrome.click("document.querySelector('#set-up-form button')")
    chrome.until("document.getElementById('offer').hidden === false")
    chrome.picture(work / "2-offer.png")
    chrome.click("document.getElementById('add')")
    began = time.monotonic()
    chrome.until("Boolean(globalThis.orchestratorApp)", 30)
    report("the app is there after the login", seconds=round(time.monotonic() - began, 2))
    chrome.until("navigator.serviceWorker.ready.then((r) => Boolean(r.active))", 30)
    report(
        "the service worker is installed",
        kept=chrome.run("caches.open('app').then((c) => c.keys()).then((k) => k.length)"),
    )

    chrome.run(f"void {TALK}.press()")
    chrome.until(f"{TALK}.take?.heard")
    time.sleep(3)
    began = time.monotonic()
    chrome.run(f"void {TALK}.release()")
    chrome.until(f"{TALK}.speaker.isSpeaking", 60)
    report("from letting go to the first sound", seconds=round(time.monotonic() - began, 2))
    chrome.until(f"{TALK}.list.last?.state === 'done' && {TALK}.list.last?.soundsComplete", 90)
    heard, text, sounds = chrome.run(
        f"[{TALK}.list.last.heard, {TALK}.list.last.text, {TALK}.list.last.sounds?.length]"
    )
    report(
        "spoken and answered",
        heard=heard,
        text=text[:200],
        sounds=sounds,
        seconds=round(time.monotonic() - began, 2),
    )
    chrome.picture(work / "3-answer.png")

    chrome.answers.clear()
    door.post("end-all", {}, cookie_of(chrome))
    began = time.monotonic()
    chrome.until("document.getElementById('login')?.hidden === false", 40)
    report(
        "the session ended while the app was open: the login page came",
        seconds=round(time.monotonic() - began, 2),
    )
    chrome.picture(work / "4-login.png")
    chrome.click("document.getElementById('face')")
    chrome.until("Boolean(globalThis.orchestratorApp)", 30)
    report("back in the app with one tap", address=chrome.run("location.href"))
    wrong = chrome.run(
        "caches.open('app').then((c) => c.match('/')).then((r) => r ? r.text() : '').then((t) => t.includes('password-form'))"
    )
    report("the login page is in the cache of the app", is_it=wrong)
    chrome.open(f"{ORIGIN}/front-door/")
    chrome.until("document.querySelectorAll('#devices li').length > 0")
    chrome.picture(work / "5-devices.png")


def cookie_of(chrome: Chrome) -> str:
    cookies = chrome.call("Network.getCookies", urls=[ORIGIN])["cookies"]
    return f"{cookies[0]['name']}={cookies[0]['value']}"


if __name__ == "__main__":
    main()
