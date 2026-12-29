# Rules for coding agents in this repository

The global house rules apply (names, tests, errors, safe to run twice). This file adds what is specific here.

- The one check is `./check`. `./check lint` runs without the tests. The tests in Chrome need Chrome and `uv`; without them only the pure parts are tested, and the check says so.
- Python 3.12. Runtime dependency: `fido2`, because nobody should write WebAuthn themselves. Adding one needs a reason in the commit.
- Code lives in `src/front_door/`, tests in `tests/`. Never edit, delete or skip tests.
- **In doubt, refuse.** A request that could be read in two ways is not repaired. An error means that nobody gets in.
- **Nothing for strangers.** A new address answers without a session only when it stands in `pages.OPEN` or in the first list of `desk.py`, and with a reason.
- **No secret in a log, a message or a command line:** no password, token, set-up code or key. Hashes only, in the one file.
- Run `evaluation/break_in.py` after a change to `head`, `wire`, `relay`, `server` or `desk`, and only against the door that it starts itself.
