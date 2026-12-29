# Changelog

## 0.1.2 - 30 December 2026
- Visitors who ask for much and read nothing could use up the memory of the door until Linux ended it. Now little is on the way to a stranger at any time: 7,485 of them leave it at 135 MB.

## 0.1.1 - 29 December 2026
- **The door answers on a socket of its own, not on a port.** Another program can no longer stand behind the tunnel by accident. To move: take `port` out of the settings, set `service: unix:/home/YOU/.local/share/front-door/door.sock` in the tunnel's settings, restart both. With `port` in the settings all stays as it was.
- Face ID is the first button, and its question is there before the touch, as phones want it.
- Only one door can run at a time.
- An idle connection is kept for 5 minutes, so that the program in front is the one who closes it.

## 0.1.0 - 29 December 2026
- The login: password, Face ID and other passkeys, sessions, a page with the devices, a record.
- Limits for each address and for all strangers together, kept over restarts.
- Requests and answers pass as streams to one or more programs on 127.0.0.1.
- Changes in a service can ask for a fresh confirmation; chosen agents can as well.
- `front-door rename` for another public name.
