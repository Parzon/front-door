# 4. The password closes for everybody, the passkey does not

**Situation.** An attacker with many addresses passes every limit for one address. A limit for all together lets an attacker lock the owner out.

**Choice.** Thirty tries an hour for all, then the password is closed for an hour. Passkeys and sessions go on: a key cannot be guessed, so it needs no such limit.

**Price.** Under a lasting attack a device without a passkey and without a session cannot log in. `front-door unblock all` opens it at the server.
