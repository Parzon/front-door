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

When there is a list, the door takes the last address. **Behind Cloudflare `x-forwarded-for` would work too, but behind Funnel or a relay `cf-connecting-ip` would be whatever the visitor likes.** So never leave it at the default there. Tried on 29 December 2026: Caddy 2.11.9 in front of the door on one machine (`evaluation/behind_caddy.py`): made-up addresses were ignored, sound, events and 300 requests on kept connections passed. Not tried: Funnel, and a relay on another machine.

## 1. Another domain on the same tunnel
The new domain must be a zone in the same Cloudflare account.
1. In `~/.config/front-door/tunnel.yml` change `hostname` to the new name. During the move both names may stand there, but the door answers only to one.
2. `cloudflared tunnel route dns TUNNEL-NAME agent.new-domain.org` makes the DNS entry.
3. `systemctl --user restart front-door-tunnel`, then the steps above. `visitor_header` stays.

## 2. Tailscale Funnel: no domain at all
A public `https://MACHINE.TAILNET.ts.net` that Tailscale brings to this machine. The phone needs no app and no VPN; our login stands behind it. **TLS ends on this machine**, so nobody on the way can read along. That is its advantage over Cloudflare.

What the [official page](https://tailscale.com/kb/1223/funnel) said on 29 December 2026:
- available for all plans, "currently in beta";
- only the ports 443, 8443 and 10000, only names in `ts.net`, only TLS;
- "subject to non-configurable bandwidth limits". The number is not given, so try a talk before you rely on it.

A port is either public or for the tailnet, never both. **On this server all three are used today** (443 voice agent, 8443 Flight Deck, 10000 Apple Bridge, each for the tailnet only), so one must be given up first; 443 is the natural one, because the voice agent is then reached through the door.
1. In the admin console: HTTPS certificates on, and the `funnel` attribute for this machine. The first `tailscale funnel` command leads there.
2. Funnel leads to a port. (Tailscale can use a socket too, but then it changes the Host, by its [source](https://github.com/tailscale/tailscale/blob/main/ipn/ipnlocal/serve.go), and the door refuses.) So write `port = 29970` into the settings and **reserve that number**: when the door is down, strangers would reach any other program that listens there. Better still, stop Funnel whenever the door is stopped for long.
3. `tailscale serve --https=443 off`, then `tailscale funnel --bg --https=443 http://127.0.0.1:29970`.
4. `front-door rename https://MACHINE.TAILNET.ts.net` (with `:8443` or `:10000` at the end for those ports), `visitor_header = "x-forwarded-for"`, restart.

To know:
- **Look twice at the number after `http://127.0.0.1:`.** Any other one makes a program public that has no login.
- The name is written into public lists of certificates, so strangers will knock. That is what the login is for.
- Browsers keep cookies for a machine, not for a port. The two other ports would get the door's cookie from the owner's browser. They are the owner's own programs, but one with a hole would see it.
- There is no Cloudflare in front that holds back floods.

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
