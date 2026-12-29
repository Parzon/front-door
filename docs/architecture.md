# Architecture

Four zoom levels (the C4 model). Stop reading when you know enough. Every diagram must be true today.

## Level 1: Context
A server at home or in an office runs a voice agent and a control panel that trust everybody who reaches them. The owner wants to use them from a phone anywhere, without a VPN. Front door lets the owner in and nobody else.

```mermaid
flowchart LR
  owner([Owner with a phone])
  strangers([Everybody else on the internet])
  way[Cloudflare, Tailscale Funnel or a relay]
  door[Front door]
  voice[Voice agent]
  panel[Control panel]

  owner & strangers -->|"https://agent.example.org"| way
  way -->|"every request, with the visitor's address"| door
  door -->|"only with a session"| voice & panel
  voice -->|"did anybody try to get in?"| door
```

It does not protect against programs that run on the server itself: those reach the voice agent directly.

## Level 2: Containers

```mermaid
flowchart LR
  tunnel["cloudflared (own tunnel, own settings)"]
  service["front-door serve (Python), door.sock"]
  command["front-door setup, status, unblock ... (command line)"]
  file[("door.sqlite3, mode 600")]
  voice["orchestrator, 127.0.0.1:9960"]
  panel["Flight Deck, 127.0.0.1:9940"]

  tunnel -->|"HTTP/1.1, CF-Connecting-IP"| service
  service -->|"HTTP/1.1, one connection for each request, no cookie"| voice
  service -->|"/panel/, changes only after a fresh confirmation"| panel
  service -->|"reads and writes"| file
  command -->|"reads and writes"| file
```

| Container | Technology | Runs as | Lost if it dies |
|---|---|---|---|
| Service | Python 3.12, asyncio, `fido2` | systemd user unit `front-door` | Running requests; the short-term allowances of requests |
| Command line | The same program | A command | Nothing |
| File | SQLite, WAL, flushed at every change | `~/.local/share/front-door/` | Then nobody gets in until `front-door setup --again` |
| Tunnel | cloudflared | systemd user unit `front-door-tunnel` | The way in from outside |

The service and the command line share the file and nothing else. The service keeps no copy in memory, so `setup --again` and `log-out-all` work at once, also on answers that are streaming.

## Level 3: Components

```mermaid
flowchart TB
  main["__main__"] --> server & house & words & place
  server --> desk & relay & wire & visitor & pages & passing & limits & place
  relay --> wire & passing
  wire --> head
  passing --> head & settings
  visitor --> head
  desk --> house & password & limits
  house --> owner & sessions & tries & passkeys & record & store
  tries --> record & limits
  owner & sessions & passkeys & record --> store
```

| Module | One job | Pure? |
|---|---|---|
| `head` | Read the head of a message strictly; refuse everything doubtful | yes |
| `visitor` | The visitor's address, as limits count it | yes |
| `limits` | How many tries, how long a pause, how many requests in a while | yes |
| `passing` | What a request and an answer look like on the other side | yes |
| `password` | Which passwords are good enough; make and check the hash | yes, but for the salt |
| `settings` | The settings file; change the public name in it | reads a file |
| `store` | The SQLite file, its mode, its version, damage | no |
| `place` | One door at a time; the socket where it answers | files |
| `record` | The table of what happened | through `store` |
| `owner` | The password's hash, the set-up code, the door's own secret | through `store` |
| `sessions` | Devices that are logged in; the cookie | through `store` |
| `tries` | Counting wrong passwords; who is blocked; closing for all | through `store` |
| `passkeys` | Questions to devices and their answers | through `store` |
| `house` | All of these together, for one public name | through `store` |
| `desk` | The questions of the door's own pages: log in, set up, devices | clock and sleep are passed in |
| `pages` | The door's own files, read once | reads files |
| `wire` | One connection: bytes with time limits | sockets |
| `relay` | One request to a service and its answer back, as streams | sockets |
| `server` | Which request gets what | sockets |
| `words` | The state in simple words, for a terminal and for a voice | yes |
| `__main__` | The command line | no |

`src/front_door/web/` holds the pages: `login` (at every address), `devices`, and `confirm.js` for the pages behind the door.

## Level 4: Code

**What happens to a request** (`server._route`), in this order. The first refusal ends it.

1. The head must be readable in one way only, and the length of the body certain.
2. Host is the public name.
3. The visitor's address is there. Without one no limit could count.
4. A POST, and everything else that names an Origin, comes from our own page.
5. The cookie leads to a session, unless a page of another site or of a sister site asks inside itself.
6. The allowance: 120 requests at once and 2 a second for a stranger's address, 1200 and 30 for a session.
7. The door's own questions; its open files; for a stranger the login page or 401; for the owner the service.

**A wrong password** is counted before it is checked and taken back when it was right. So tries at the same moment, or a power cut in the middle, are never free.

```mermaid
stateDiagram-v2
  [*] --> free
  free --> free: right, or fewer than 5 wrong
  free --> paused: 5th wrong, 15 min, then 1, 4, 16, 64 h, a week
  paused --> free: time is over, or unblock
```

**A question to a passkey** is `time | random | HMAC(secret, purpose | time | random)`. It needs no memory, so a flood of strangers cannot push out the owner's question. An answer that was right is kept until its question is too old: it counts once.

**Room for the owner.** At 1,500 connections the one that has served no session for the longest time is ended for the new one. A connection that answers a session is never ended for that.

**A session** ends at `min(used_at + 30 days, created_at + 90 days)`. `used_at` is written once an hour. `confirmed_at` is the last time that the owner showed the face or the password; for 10 minutes it counts as fresh.

**Only the door can be behind the tunnel.** cloudflared leads to a socket in the door's own folder (mode 700), not to a port. When the door is down nobody answers there, and a stranger gets a 502. A lock lets only one door run, and only its holder may take away a socket that a killed door left behind.

## Across all levels
- **Where state lives.** One file. The public name lives in the settings; the file remembers which name its sessions and passkeys belong to, and lets go of them when the name is another one.
- **What comes in from outside.** Every byte is untrusted until there is a session, and the headers also after that. User agents become one of a few fixed words.
- **When the power goes.** A change is on disk before its answer is sent. Sessions, blocks and counts are there after a restart; only the allowances of requests begin anew.
