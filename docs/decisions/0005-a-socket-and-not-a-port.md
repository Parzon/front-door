# 5. The tunnel leads to a socket and not to a port

Date: 29 December 2026

**Situation.** A port of 127.0.0.1 belongs to whoever takes it first. While the door was not running, another program had its port, and the tunnel would have led strangers there without a login.

**Choice.** The door answers on a Unix socket in its own folder of mode 700, and `cloudflared` leads there (`service: unix:/...`). A lock lets only one door run at a time.

**Rejected.** A reserved port: a rule that somebody will forget. A socket held by systemd: it keeps others out as well, but adds a second unit, and requests would wait for a door that does not start instead of being refused at once.

**Cost.** Tailscale calls a program behind a socket "localhost", so on the socket the door reads the name from `X-Forwarded-Host` (`visitor.name_of`). A program in front that cannot use a socket at all still needs `port` in the settings, with the old risk.
