# Security

Written for the time when the agent behind this door can read the owner's mail. So the question is not only "can somebody get in", but also "what can be seen on the way, what does a lost phone give away, and how does the owner notice".

## What the door promises
1. Without a session nothing behind it is reached, and nothing about it is said: every address gives the login page or a 401.
2. A password can be guessed 30 times an hour by everybody together. It has at least 12 characters and is not one of 46,045 that many people use.
3. A stranger cannot lock the owner out of a device that is logged in or has a passkey.
4. The owner sees who is inside and who tried, and can end every session at once: on the page `/front-door/`, or at the server with `front-door log-out-all`. Answers that are on their way stop within 5 seconds.
5. Where it is switched on, a change needs a face or the password from the last 10 minutes; so do chosen agents.
6. The file holds hashes only: scrypt for the password, SHA-256 for tokens and codes, which are random with 256 bits. Its mode is 600.

## Who could try, and what stands in the way

| Who | What stands in the way | What stays open |
|---|---|---|
| Somebody on the internet | 401 for everything, limits, strict reading of requests | Floods that fill the line. Cloudflare holds back most of them |
| Somebody who knows the password | The record names every login, and the page lists the device | He is in. There is no second factor after the password: a long password from the iPhone's own suggestion is the protection |
| Somebody with the unlocked phone | Chosen agents and changes in the panel ask for Face ID again | Everything else for up to 30 days. End the session from another device, or `front-door setup --again` |
| Somebody who knows the phone's code | | Face ID falls back to the code, so he can confirm as well. `front-door setup --again` at the server |
| Another website in the owner's browser | Origin check, SameSite=Strict, `Sec-Fetch-Site`, no framing | |
| A sister site (another name under the same domain) with a hole in it | The same; `__Host-` keeps it from setting our cookie | |
| A page or a mail that the agent reads | Not the door's work: the app escapes what it shows, and its policy allows no foreign script | **A hole in the app or in the panel is a hole in both:** they share one address and one session. Within 10 minutes of a confirmation it could also switch things |
| Cloudflare | Nothing: TLS ends there | It could read what passes, **also the password and the mail that is read out**. With Tailscale Funnel TLS ends on this machine: [moving.md](moving.md) |
| A program under the owner's account on the server | Nothing: it can ask the services directly and read the file | Such a program is inside already |
| Another program on the server that listens where the door should be | The tunnel leads to a socket in the door's folder, which only the door makes, and only one door can run | With `port` in the settings: that number must be reserved |
| Another account on the server | The folder has mode 700, so it cannot reach the socket and claim another visitor's address | With `port` it could |
| Somebody with the disk or a backup | Hashes only | The disk is not encrypted, as far as this program knows. An old copy of the file brings back sessions that were ended: after restoring one, run `front-door setup --again` |

## What was tried
`evaluation/break_in.py` starts a door of its own on 127.0.0.1 and attacks it. Result of 29 December 2026, 21:08, with 14 other jobs on the machine:

| Tried | What happened |
|---|---|
| 20,000 broken requests without a session: bytes put in, taken out and changed where programs read requests differently | None arrived behind the door, none was answered with 200 or 500 |
| 20,000 more with a session and a second request hidden in the body | 1,321 arrived whole, none of the hidden ones, none with a foreign Host or Transfer-Encoding |
| TLS, HTTP/2, HTTP/0.9 and zeros at the plain port | Refused, connection closed |
| 1,000 passkey answers with one false character, or a wrong type | All 401 |
| The same right passkey answer 20 times at once | One got in |
| The same set-up code 10 times at once | One worked |
| 500 guesses at once from 500 addresses | 30 were looked at; the owner's session went on, and a passkey let him in within 0.14 s, 15 times out of 15. A password would have had to wait: 8 s, and more than 20 s when the machine was very busy; after the burst it is closed for an hour |
| 1,000 senders that send a part and wait | The owner waited 1.0 ms, at most 18 ms. All 1,000 were cut off within 12 seconds |
| 11,975 false set-up codes and keys while the owner works | The owner waited 7.7 ms, at most 15 ms. Each could have cost a write to the disk; now few do |
| 20,000 strangers, each from another network | 4,753 answers a second, no growth of memory |
| Private answers under names like `/api/news/a.css` | Marked `no-store` for caches on the way |

The tests in `tests/` repeat the rest at every change, in a real Chrome where that matters:
- made-up cookies, two cookies, a cookie of an ended session; the wrong Host, Origin "null", no Origin, no visitor's address;
- a wrong, empty, missing, very long password, and any password before the set-up: the same words, the same headers, the same time (1.00 s);
- a passkey without a look at its owner, of another site, from inside a frame, with an old question, with a question that was meant for adding a key, with a copied counter;
- a foreign and a sister site that send forms, `fetch` and frames: nothing arrives behind the door;
- headers that claim to come from 127.0.0.1 or name another address, method or agent: not passed on;
- a kill during the counting of tries, 20 times: no try is forgotten, the file is whole;
- the file and the log contain no password, no wrong password and no token.

**Found on the way, and repaired:** requests of a sister site carried the cookie; every false code cost a write to the disk; an answer that was waited for could still go out up to 20 seconds after the session had ended; a service that refused early could look like a broken connection.

**Found when it was installed, on 29 December 2026:** a program under test had taken the port of the door, which was not running yet. The tunnel would have led strangers to it without a login. Since then the tunnel leads to a socket that only the door makes.

**Found by a second reader on 29 December 2026, and repaired with a test for each:**
- A login with the old password that was being checked while the owner ran `front-door setup --again` began a session all the same. The hash is now compared once more in the same step that begins the session. The search for more of the kind found another: a question whose body came slowly could still act for a session that had ended meanwhile, even add a key.
- The answer to a HEAD could have a body. On a connection that a proxy shares between visitors it would have spoiled the beginning of the next answer.
- A header with 31,000 blanks and a forbidden character kept the whole door busy for two seconds.
- 512 half-sent logins closed every login, and 1,520 requests with a body that never came took every connection, also from the owner. Now the connection that has served no session for the longest time makes room: whoever waits on purpose is always older than the owner.
- After an answer to a body that was not wanted, a second answer could follow on the same connection.
- With a full disk an owner who was logged in got 503 for everything.
- Sixty false codes pushed a stranger's successful login out of the list that the owner sees. Who came in now stands apart from who tried, and `status` and the voice ask "Was that you?" when an address that guessed logs in afterwards.
- A passkey answer with 11,000 brackets caused an unexpected error (500) and a long entry in the log.

**Third round, over the socket:** no way in. Repaired: `setup --again` with a damaged file did not shut out who was inside while the door ran, and did not say so; now it refuses until the door is stopped. A burst of visitors was refused at the socket. A device whose key had been taken away was never offered a new one.

**Found by the second reader on 30 December 2026, and repaired:** 150 visitors a second who each ask ten times for the largest icon and read nothing ended the door after 17 seconds under the memory limit of its unit (768 MB, no swap). What an ended connection has not read counts as memory of the door until the other side goes. Now at most 8 kB are on the way to a stranger; the same for 50 seconds, 7,485 visitors: 135 MB, and somebody else waits 2 ms (`evaluation/memory.py`).

## What nobody has tried yet
- A real iPhone: Face ID, the password manager, the app from the home screen.
- Cloudflare itself with bad intent. The real `cloudflared` 2025.9.1 was tried without the internet (`evaluation/behind_cloudflared.py`): strangers, the owner, 5 MB of sound, events, limits by address, and a door that is killed. Caddy as well.

## Settings at Cloudflare that matter
The door marks every answer as private and `no-store` for Cloudflare. These settings of the zone could undo that or break pages. For this name:
- **Cache:** no "Cache Everything" rule may match. Best is a Cache Rule "bypass cache" for this host name.
- **Off:** Rocket Loader, Email Address Obfuscation, automatic Web Analytics (they put scripts into pages, which the policy then blocks), and Pseudo IPv4 "Overwrite Headers" (it hides the visitor's address).
- **On:** "Always Use HTTPS", least TLS version 1.2.
- **No Worker** on this name: requests of a Worker can change the address of the visitor.

## If something seems wrong
1. `front-door log-out-all` ends every session, `front-door setup --again` also takes the password and the keys.
2. `systemctl --user stop front-door-tunnel` closes the way in from outside. The way over Tailscale stays.
3. `front-door status` and the page `/front-door/` show the record of what happened. It is kept for 180 days, without passwords.
