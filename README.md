# Front door

The login in front of a private web app, so that it can stand on the public internet. For one person and one server.

**Status:** built and tested on one machine on 29 December 2026. In front of a voice agent since the same evening.

## What it does

A program on your server listens on 127.0.0.1 and trusts whoever reaches it. Front door stands before it. Every request without a session gets the login page or a 401, and learns nothing else. You get in with Face ID, or with a password.

```
phone -> Cloudflare (or Tailscale Funnel, or a relay) -> front-door (a Unix socket) -> your app 127.0.0.1:9960
                                                                                   \-> a second one under /panel/
```

```
$ front-door status
The door answers.
1 key (Face ID or fingerprint), 2 devices logged in:
  iPhone, Chrome, since 29 Dec 21:04, last used 29 Dec 21:30
  Mac, Safari, since 29 Dec 21:10, last used 29 Dec 21:10
Blocked until 29 Dec 21:52: 198.51.100.9
In the last 24 hours there were 5 wrong tries from 1 address. Nobody logged in from there afterwards.
Who came in, and what was changed:
  29 Dec 21:10  Logged in with the password (Mac, Safari, 203.0.113.7)
  29 Dec 21:04  Face ID or a fingerprint was added (iPhone, Chrome, 203.0.113.7)
What strangers did:
  29 Dec 21:37  Address blocked for a while (198.51.100.9)
  29 Dec 21:37  Wrong password (198.51.100.9), 5 times
```

- **Wrong passwords:** five from one address, then a pause of 15 minutes, 1 hour, 4, 16 and 64 hours, a week. 30 an hour from everybody together, then the password is closed for an hour. Face ID and devices that are logged in go on, so nobody can lock you out.
- **Sessions:** 30 days, renewed by use, 90 days at most. A page lists your devices and ends each one, or all.
- **Fresh confirmation:** changes in a service can ask for Face ID or the password from the last 10 minutes.
- **Streams:** sound up to 30 MB, server events, waiting requests and ranges pass through as they come.

## Run it

```bash
git clone https://github.com/Parzon/front-door && cd front-door
./check                                                     # needs uv (https://docs.astral.sh/uv/)
mkdir -p ~/.config/front-door
cp settings.example.toml ~/.config/front-door/settings.toml # then write your public name and your app's port into it
uv run front-door setup                                     # prints an address; open it on your phone within 30 minutes
uv run front-door serve
```

Something must bring the public name to the door's socket, `~/.local/share/front-door/door.sock`: see [docs/deploy/](docs/deploy/) for a Cloudflare Tunnel and [docs/moving.md](docs/moving.md) for the other ways.

| Command | What for |
|---|---|
| `front-door status` | Who is inside, who tried, who is blocked. Exit code 1 when the door does not answer |
| `front-door blocked`, `front-door unblock ADDRESS` or `all` | Let somebody in again |
| `front-door log-out-all` | End every session |
| `front-door setup --again` | A lost phone or password: ends all sessions, takes the password and all keys away, at once |
| `front-door rename https://NEW` | Another public name |
| `front-door agent` | Answers a voice assistant: "did anybody try to get in?" ([docs/agent.toml](docs/agent.toml)) |

## For the app behind it

- An expired session is a 401 with `X-Front-Door: login`. Load the page again: the login page stands at the same address and leads back to it.
- A 403 with `X-Front-Door: confirm` means: ask for Face ID, then send the same request again. `const { confirmOwner } = await import("/front-door/confirm.js")` does it.
- `/front-door/` is the page with the devices. `/app.webmanifest`, `/icons/icon-180.png`, `-192`, `-512` and `/apple-touch-icon.png` are answered by the door.
- The app sees `Host: 127.0.0.1:PORT` and a matching `Origin`, and only headers from a short list ([passing.py](src/front_door/passing.py)). It never sees the cookie.
- No WebSockets, and no answers with `Transfer-Encoding: chunked` from the app: give a length, or close the connection at the end.

## How it is built

Python 3.12 and its standard library, SQLite, and Yubico's `fido2` for passkeys. [docs/architecture.md](docs/architecture.md) shows it at four zoom levels, [docs/security.md](docs/security.md) says what was tried against it and what stays open, [docs/decisions/](docs/decisions/) why it is as it is.

## Limits

- One owner. There are no users and no roles.
- Whoever runs programs under your account on the server is inside already.
- With Cloudflare in front, Cloudflare can read everything that passes, also the password. See [docs/security.md](docs/security.md).

## Licence

MIT. [fido2](https://github.com/Yubico/python-fido2) is BSD-2-Clause, its dependency `cryptography` Apache-2.0 or BSD-3-Clause. The [B612](https://github.com/polarsys/b612) typeface is under the SIL Open Font License (`src/front_door/web/OFL.txt`). The list of common passwords comes from [SecLists](https://github.com/danielmiessler/SecLists), MIT.
