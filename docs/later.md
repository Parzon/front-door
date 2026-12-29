# Not built, but thought through

## An iPhone Shortcut that may only send
**Today** the Apple Bridge (home-inbox, 127.0.0.1:9950) is reached over Tailscale with its own token. A Shortcut has no cookie and no Face ID, so the door would refuse it.

**It is easy to add,** about 150 lines with tests:
- `front-door key add "iPhone share sheet"` prints a random key of 256 bits once and keeps its hash. The page with the devices lists the keys, shows when each was last used, and withdraws one with a tap. `setup --again` withdraws all.
- One address, `POST /send/`, takes `Authorization: Bearer KEY`. It leads to exactly one path of the bridge (see its docs/api.md) and to nothing else: no reading, no asking, no other service. The bridge's own token is added by the door and never leaves the server, so the phone holds only something that can be withdrawn.
- No Origin is needed there, because no browser sends this header by itself. The size limit and the allowance are its own, and a false key counts as a wrong login of that address.

**What stays:** a Shortcut keeps the key in plain text on the phone and in iCloud. Whoever reads it can throw things into the inbox until it is withdrawn, but can read nothing. Since what arrives there is read by a model later, it is untrusted text, as today.

**Asking the agent from a Shortcut** ("may only send" is not enough for that) should not be built this way: the answers can hold mail.
