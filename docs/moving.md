# Another name, another way in

The door is tied to its public name in one place: `origin` in `~/.config/front-door/settings.toml`. A few minutes are enough to move.

**What stays:** the password, the limits, the record. **What goes:** every session and every passkey. A passkey belongs to a name; no other name can use it.

## The steps, whatever the way
1. Bring the new name to the door (one of the three ways below).
2. `front-door rename https://NEW-NAME`. It changes the settings, ends the sessions and lets go of the old keys.
3. If the way is another one, set `visitor_header` in the settings as the table says.
4. `systemctl --user restart front-door`, then `front-door status`.
5. On the phone: open the new address, log in with the password, set up Face ID. Put the new address on the home screen; the old icon can go.
6. Take the old name away: its DNS entry and its line in the tunnel's settings.

If only the settings were edited by hand, the door notices the other name at its next start and does the same as step 2.

## Which header names the visitor?
The limits count by the visitor's address. The program in front writes it, and the door believes it because only this machine reaches its port. **Without a readable address every request is refused**, so a wrong setting is noticed at once and never means "no limits".

| Way | `visitor_header` | Who writes it | What a visitor sends himself |
|---|---|---|---|
| Cloudflare Tunnel | `cf-connecting-ip` | Cloudflare ([headers](https://developers.cloudflare.com/fundamentals/reference/http-headers/)) | is overwritten |
| Tailscale Funnel | `x-forwarded-for` | `tailscaled` on this machine, from the address that Funnel reports ([source](https://github.com/tailscale/tailscale/blob/main/ipn/ipnlocal/serve.go), read on 29 December 2026) | is overwritten |
| A relay with Caddy | `x-forwarded-for` | Caddy on the relay ([reverse_proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)) | is ignored by default |

When there is a list, the door takes the last address. **Behind Cloudflare `x-forwarded-for` would work too, but behind Funnel or a relay `cf-connecting-ip` would be whatever the visitor likes.** So never leave it at the default there. Tried on 29 December 2026: Caddy 2.11.9 in front of the door on one machine (`evaluation/behind_caddy.py`): made-up addresses were ignored, sound, events and 300 requests on kept connections passed. Not tried: Funnel itself, and a relay on another machine.

## 1. Another domain on the same tunnel
The new domain must be a zone in the same Cloudflare account.
1. In `~/.config/front-door/tunnel.yml` change `hostname` to the new name. During the move both names may stand there, but the door answers only to one.
2. `cloudflared tunnel route dns TUNNEL-NAME agent.new-domain.org` makes the DNS entry.
3. `systemctl --user restart front-door-tunnel`, then the steps above. `visitor_header` stays.

## 2. Tailscale Funnel: no domain at all
A public `https://MACHINE.TAILNET.ts.net` that Tailscale brings to this machine. **The phone needs no Tailscale app:** it is an ordinary address for any browser, and our login stands behind it.

### What it changes
| | Cloudflare Tunnel | Tailscale Funnel |
|---|---|---|
| Where TLS ends | At Cloudflare. It could read everything that passes: the password, the voice, mail that is read out | On this machine. Tailscale's relays pass on what they cannot read |
| Who could read all the same | Cloudflare, without anybody noticing | Whoever controls `ts.net` could get a certificate for this name and stand in between. That would show in the public lists of certificates |
| Floods | Cloudflare holds back most | Nobody does |
| The name | Your domain | `ts.net`, given by Tailscale |
| Promise | Free plan, no promise of speed | "currently in beta", "subject to non-configurable bandwidth limits", number not given ([official page](https://tailscale.com/kb/1223/funnel), 29 December 2026). Available on all plans |

### Measured on this server, 29 December 2026, 21:45
| | |
|---|---|
| The tunnel to Cloudflare | 5 ms, to Mumbai |
| A visitor in this office who opens the public address | Lands at Cloudflare in **Marseille**, 104 ms away, and comes back to Mumbai: **0.23 to 0.70 s for each request** on an open connection, 0.7 to 5.2 s for the first one (six tries, while the machine was busy). The door itself needs less than 1 ms |
| Tailscale's nearest relay | 18 ms, in Mumbai |
| **Funnel itself** | **Not measured.** It needs a public address that is not switched on, and nobody outside knows which relay Funnel would choose |

Where a phone lands depends on its network. Open `https://YOUR-NAME/cdn-cgi/trace` on it and look at `colo`: `BOM` is Mumbai, `MRS` is Marseille. When it is far away, Funnel may well be quicker.

**What a talk needs:** 32 kB a second upwards while you speak, 48 kB a second downwards while it answers, and 1.5 MB once when the app is opened for the first time (calculated from the formats and the size of the files). That is little, but the limit of Funnel is not known, so try it.

### What it takes
1. **HTTPS and the attribute `funnel`** for this machine in the admin console. This server has both, and may use the ports 443, 8443 and 10000.
2. **One of these ports.** A port is public or for the tailnet, never both, and here all three are used for the tailnet (443 voice agent, 8443 Flight Deck, 10000 Apple Bridge). Give up 443: the voice agent is then reached through the door, from the tailnet as well.
3. **The door from 0.1.1 on.** Funnel leads to its socket, as cloudflared does. Tailscale names a program behind a socket "localhost" and writes the real name and the visitor's address into `X-Forwarded-Host` and `X-Forwarded-For`, over whatever the visitor sent ([source of 1.104.5](https://github.com/tailscale/tailscale/blob/v1.104.5/ipn/ipnlocal/serve.go), `addProxyForwardedHeaders`). The door knows that. Tried here with requests of that form, not with Tailscale itself.
4. **A new Face ID and a new icon** on each device: ten minutes for the owner.

### Try it first, without touching the live door
A second door with its own data, on the port of Flight Deck for half an hour. The voice agent behind it is the real one.
1. `trial.toml`: `origin = "https://MACHINE.TAILNET.ts.net:8443"`, `visitor_header = "x-forwarded-for"`, `data = "~/.local/share/front-door-trial"`, and the same `[[service]]`.
2. `front-door --config trial.toml setup`, then `front-door --config trial.toml serve`.
3. `tailscale funnel --bg --https=8443 unix:$HOME/.local/share/front-door-trial/door.sock`. This takes 8443 away from Flight Deck. **Read the line twice: this command makes something public.** Then `tailscale funnel status`.
4. On the phone: Tailscale app off, mobile data. Open the address of the set-up, set up Face ID, talk for ten minutes. Compare with the same talk through Cloudflare.
5. Afterwards: `tailscale funnel --https=8443 off`, `tailscale serve --bg --https=8443 http://127.0.0.1:9940`, and stop the second door.

### Move
1. `tailscale serve --https=443 off`, then `tailscale funnel --bg --https=443 unix:$HOME/.local/share/front-door/door.sock`.
2. `front-door rename https://MACHINE.TAILNET.ts.net`, `visitor_header = "x-forwarded-for"` in the settings, restart the door.
3. `systemctl --user disable --now front-door-tunnel`, and take the DNS entry away.

To know:
- The name is written into the public lists of certificates, so strangers will knock. That is what the login is for.
- Browsers keep cookies for a machine, not for a port. The programs on the two other ports would get the door's cookie from the owner's browser. They are the owner's own, but one with a hole would see it.
- Do not lead Funnel to a port instead of the socket: when the door is down, strangers would reach whatever listens there.

## 3. A small rented server as a relay
Any small server with a public address, a domain that points to it, and [Caddy](https://caddyserver.com). This machine opens the connection outwards, so no port is opened here.
1. On this machine, as a service: `ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -R 127.0.0.1:9970:/home/YOU/.local/share/front-door/door.sock relay@RELAY`, with a key that may do nothing but this (`restrict,port-forwarding,permitlisten="127.0.0.1:9970"` in the relay's `authorized_keys`).
2. On the relay, the whole `Caddyfile`:
   ```
   agent.new-domain.org {
       reverse_proxy 127.0.0.1:9970 {
           flush_interval -1
       }
   }
   ```
   Caddy gets the certificate by itself, keeps the Host, and writes `X-Forwarded-For`.
3. `front-door rename https://agent.new-domain.org`, `visitor_header = "x-forwarded-for"`, restart.

TLS ends on the relay: whoever controls it can read along, as with Cloudflare. It costs a few euros a month and is one more machine to keep up to date.
