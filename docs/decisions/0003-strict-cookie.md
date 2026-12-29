# 3. SameSite=Strict, and a page that notices it

**Situation.** With `SameSite=Strict` a browser leaves the cookie out when a link in another app or page opens ours. The owner would be asked to log in although the session is there.

**Choice.** Strict all the same. The login page first asks `/front-door/who`, which is a request of our own page and has the cookie, and loads the address again when the owner is inside.

The cookie also goes along with requests from sister sites (other names under the same domain). Those are recognised by `Sec-Fetch-Site` and treated as a stranger's.

**Price.** A link from elsewhere takes one more round trip.
