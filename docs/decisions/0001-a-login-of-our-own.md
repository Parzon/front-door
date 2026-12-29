# 1. A login of our own instead of Cloudflare Access or a VPN

**Situation.** The owner wants to reach the voice agent from a phone without a VPN app. Cloudflare Access could ask for a login before the tunnel.

**Choice.** A small program of our own, for one user: a password, passkeys, sessions, limits. Only passkeys use a library (`fido2` by Yubico); password hashing is `scrypt` from Python's standard library.

**Price.** Mistakes are ours. So the program does little, refuses what it does not understand, and is attacked by its own test (`evaluation/break_in.py`).

**Instead of.** Cloudflare Access ties the login to Cloudflare, and the owner may give up the domain. A VPN needs an app that is switched on.
