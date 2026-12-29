# 2. The login page stands at every address, with the status 401

**Situation.** After a session ends the owner should come back to the same place. The app has a service worker that keeps every page that arrives with the status 200.

**Choice.** No redirect and no `?next=`: a stranger gets the login page at the address that was asked for, with the status 401. After the login the page loads its own address again.

**Price.** Programs that expect a redirect to a login see a 401.

**Instead of.** A redirect to `/login?next=...`: the service worker would follow it and keep the login page as if it were the app, and `next` is a well-known hole.
