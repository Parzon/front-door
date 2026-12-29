"""How much memory can strangers make the door use? It runs as a unit of its own with the limit of the real one and no
swap, and many visitors ask for the largest file again and again without reading any answer.

    uv run python evaluation/memory.py [--seconds 40] [--rate 150]

Exit code 1 when the door dies, needs more than half of its limit, or lets the owner wait.
"""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from door import ORIGIN, Standin, request  # noqa: E402

LIMIT_MB = 768


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=40)
    parser.add_argument("--rate", type=int, default=150)
    arguments = parser.parse_args()
    work, standin = Path(tempfile.mkdtemp(prefix="fdm-")), Standin()
    config = work / "settings.toml"
    config.write_text(
        f'origin = "{ORIGIN}"\ndata = "{work}/data"\n[[service]]\nname = "voice"\npath = "/"\nport = {standin.port}\n'
    )
    unit = work.name
    limits = ["-p", f"MemoryMax={LIMIT_MB}M", "-p", "MemorySwapMax=0", "-p", "LimitNOFILE=16384"]
    call = ["systemd-run", "--user", "--quiet", f"--unit={unit}", *limits, "-E", f"PYTHONPATH={ROOT}/src"]
    subprocess.run([*call, sys.executable, "-m", "front_door", "--config", str(config), "serve"], check=True)
    path = str(work / "data" / "door.sock")
    while not os.path.exists(path):
        time.sleep(0.05)
    group = subprocess.run(
        ["systemctl", "--user", "show", unit, "-p", "ControlGroup", "--value"],
        capture_output=True,
        text=True,
        check=True,
    )
    memory = Path("/sys/fs/cgroup" + group.stdout.strip()) / "memory.current"
    held, waits, most, good = [], [], 0, True
    began = time.monotonic()
    try:
        while (now := time.monotonic() - began) < arguments.seconds:
            while len(held) < now * arguments.rate:
                one = socket.socket(socket.AF_UNIX)
                one.settimeout(2)
                try:
                    one.connect(path)
                    i = len(held)
                    raw = request(
                        "GET",
                        "/icons/icon-512.png",
                        address=f"198.{18 + i // 62500}.{i // 250 % 250}.{i % 250}",
                        close=False,
                    )
                    one.sendall(raw * 10)
                except OSError:
                    pass
                held.append(one)
            started = time.monotonic()
            with socket.socket(socket.AF_UNIX) as owner:
                owner.settimeout(8)
                try:
                    owner.connect(path)
                    owner.sendall(request("GET", "/"))
                    good &= owner.recv(20).startswith((b"HTTP/1.1 401", b"HTTP/1.1 429"))
                except OSError:
                    good = False
            waits.append(time.monotonic() - started)
            if not memory.exists():
                print(f"after {now:.0f} s: the door is dead")
                good = False
                break
            most = max(most, int(memory.read_text()) >> 20)
            time.sleep(0.1)
        print(
            f"{len(held)} visitors in {now:.0f} s who read nothing: at most {most} of {LIMIT_MB} MB, somebody else waits {sorted(waits)[len(waits) // 2] * 1000:.0f} ms, at most {max(waits) * 1000:.0f} ms"
        )
    finally:
        for one in held:
            one.close()
        subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, check=False)
        standin.close()
    return 0 if good and most < LIMIT_MB / 2 and max(waits) < 1 else 1


if __name__ == "__main__":
    sys.exit(main())
