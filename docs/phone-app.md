# The phone app

[The Android app](https://github.com/Gamso/petkit-local-android) can show your devices, the timeline, photos and clips, and your
pets from outside your home network, run their buttons, change their settings,
edit a feeder's plan, and add or edit pets and their face photos. It talks to
petkit-local through the **app API**, a versioned JSON API on its own port,
`8097`. Nothing of the
panel and nothing of the device API is reachable on that port, and the app API
is reachable on neither of theirs. Writing an app of your own? See
[The app API](app-api.md).

Unlike the panel, the app API authenticates every request itself — it is meant
to be reached from the internet, through your own reverse proxy or tunnel. With
no password set it refuses every request, so mapping the port changes nothing
until you choose one.

## Setting it up

![Settings, Phone app access: the password and the signed-in phones](../assets/panel-phone-app.png)

1. **Set a password** in the panel, **Settings → Phone app access** (at least 8
   characters). The panel is the only place to set it, and the way back in if
   it is forgotten: setting it again there never asks for the old one.
2. **Map port 8097.** Under Home Assistant, in the app's **Network** settings,
   give `8097/tcp` a host port. Standalone, publish it in `docker-compose.yml`
   (there is a commented line; bind it to `127.0.0.1` if your reverse proxy runs
   on the same machine), or move it with `--app-port`.
3. **Point your reverse proxy or tunnel at that port, on a host of its own** —
   for example `petkit.example.org` → `http://<this host>:8097`. Serve it over
   HTTPS; the app sends its password and token in every login and request.
4. **Do not put forward authentication on that host** (Authelia, Authentik,
   Cloudflare Access and the like). They work by browser redirects and cookies,
   which a native app cannot follow, and petkit-local is already doing the
   authenticating.
   The proxy must also pass **WebSockets** through for live updates
   (`/app/v1/ws`): Cloudflare does by default; nginx needs the usual
   `Upgrade`/`Connection` headers on that location.
5. Sign in from the app with the password. Each phone gets its own session,
   listed under **Phone app access**, where you can sign one out or all of
   them.

**Never expose the panel (8099) or the device API (80) the same way.** The
panel has no login of its own and can flash firmware; the device API cannot
have one, because the firmware has no way to authenticate. Only `8097` is
built for the internet.

## Sessions and the password

- A session ends when the phone signs out, when you sign it out in the panel,
  when the password changes, or after **90 days without use** — every request
  extends it, so a phone in daily use never has to sign in again.
- Setting, resetting or removing the password in the panel signs out **every**
  phone. Removing it closes the app API again.
- The app can change the password too, but only by sending the current one as
  well — a stolen phone's session is not enough to lock you out. That signs out
  every other phone and keeps the one that made the change.
- Only a hash of the password and of each session token is stored, in
  `/data/app_api.json`; neither is ever an add-on option or written to the log.

## Wrong passwords and trusted proxies

Each wrong password locks the address it came from out for twice as long as
the last (1 s, 2 s, 4 s … up to 15 minutes), and an address has one password
checked at a time. Behind a reverse proxy the visitor's address is found by
itself, with nothing to set, in each of these cases:

- **a reverse proxy on your own network** (Nginx Proxy Manager, Caddy, Traefik, a
  Home Assistant app…), read from the `X-Forwarded-For` it sends;
- **Cloudflare in front of it**, read from `CF-Connecting-IP`, which is believed
  only when one of Cloudflare's own addresses handed the request over;
- **a Cloudflare Tunnel**, with or without a proxy behind it.

**Trusted reverse proxies**, on the same card, is for a proxy that reaches
petkit-local from a public or a Tailscale address, such as a rented server. Enter the
address (or CIDR) it connects from. Leave it empty otherwise.

The log names the address of every wrong password. If it is always the same one,
your proxy sends no `X-Forwarded-For`, or something before it hides who is calling
(some Docker setups do): all visitors then share one lockout. Whatever the
addresses, 100 wrong passwords in 10 minutes make every sign-in wait. A phone that
is already signed in is never affected.

## What the app can change

Exactly what Home Assistant can, through the same code, so a value is checked
and sent the same way whichever of the two changed it:

- **Buttons** — feed now, clean, deodorize, a W7H's deep clean and the rest:
  only the ones Home Assistant shows for that model. The ones the panel shows
  in red (dump the litter, start maintenance, reset a filter's date, drain a
  fountain, deep clean, flip the camera) cannot be undone, and the API refuses
  them unless the app confirms explicitly.
- **Settings** — the switches, numbers, lists and times Home Assistant can
  set, within the same bounds. That includes **Facial Recognition** on a device
  that does it, the panel's AI toggle: off, the device is given no faces to
  recognise.
- **A device's time zone** — automatic (from the zone the device reported,
  daylight saving followed) or a fixed offset, the panel's override
  (`GET`/`PUT /app/v1/devices/{id}/timezone`). A wrong one moves every meal and
  cleaning time by as many hours.
- **Pets for recognition** in proxy mode — PetKit's pets or this app's
  (`GET`/`PATCH /app/v1/settings/pets-source`); proxy mode itself is set in
  the panel only.
- **A feeder's plan** — its meals, and pausing it: paused, the meals are kept
  and the feeder is served none until it is resumed. And **one-off feeds** at a
  date and time.

A change reaches the device at once if it is connected over MQTT, otherwise on
its next poll; the app is told which. Each one is in the panel's log, marked
`app:`, and Home Assistant shows it straight away.

## Bluetooth accessories

A Bluetooth fountain (W5, W4, CTW2, CTW3) or Pura Air (K3) paired in the panel
is a device of its own in the app, as it is in Home Assistant, with the same
entities: a fountain's pump, filter and settings, a K3's liquid level and
battery. Each one names the device that relays it, and that device lists its
accessories — which is how a litter box's page knows it has a Pura Air whose
cartridge level to show.

An accessory is reached only through that device, and only while the device is
connected over MQTT. A button or setting on it is therefore sent at once or
refused: there is no poll to wait for. A K3's readings ride on its litter box's
reports, so it has no "last seen" of its own, and nothing to press.

A CTW3's drinks are synced by the phone, standing near the fountain. When the
[server reads it over its own Bluetooth](bluetooth.md), the app
leaves the fountain alone: its sync button asks petkit-local to read it now, from
anywhere the app reaches the server.

## Live updates

While the app is open it holds one WebSocket, `/app/v1/ws`, authenticated by
the same token. It is sent every device once, then only what changes: the
values that moved (at most once a second per device), a device going online or
offline, a litter box's cycle starting, pausing or ending, a new or updated
timeline card. Signing the phone out — from the app or
from the panel — closes its socket within a couple of seconds. A phone that
stops reading is disconnected rather than queued for, and simply reconnects.

## Live video

A camera's live view reaches the app through the same port and the same
tunnel, so nothing else needs mapping: go2rtc's own port (1984) stays closed.
It works for a camera whose stream the panel already shows (the camera patch is
applied and go2rtc is serving it). Two ways, both behind the same token, both
limited to the camera named in the request:

- **Fragmented MP4 over a WebSocket** — `/app/v1/devices/{id}/live`. go2rtc's
  "MSE" stream, relayed. Expect **a few hundred milliseconds to about a
  second** of delay, plus whatever the camera itself adds (not measured on
  these cameras). The first picture waits for the camera's next keyframe.
  WebRTC is not used from outside: its video travels over UDP, which a
  Cloudflare tunnel does not carry.
- **HLS** — `/app/v1/devices/{id}/live/hls/playlist.m3u8`, the fallback for a
  connection where the WebSocket keeps dropping. **Several seconds** of delay,
  the player buffering whole segments.

**At most 2 viewers per camera and 4 in all**, WebSocket and HLS together.
Each viewer is a separate copy of the video through your tunnel and upload,
and a camera has one connection to give (go2rtc shares it). One phone holds at
most one view of a camera: opening it again replaces the older view. A viewer
that arrives a few seconds after the previous one left may be told the stream
could not be opened — the camera needs a few seconds between connections — and
should simply retry.

**Check your tunnel provider's terms before watching through it.** Cloudflare's
terms for its CDN plans restrict serving video and other large files unless it
goes through a product sold for it, and a tunnel's traffic crosses that same
network. A live view to your own phone is small next to what that rule is
about, but it is video: read the current terms for your plan, keep the caps,
and watch on the LAN (the panel) when you are home. Other providers have terms
of their own.

## Talking through a camera

The app can talk through a camera's speaker the way the panel's **Talk** button
does, through the same port and the same token: apply **Two-Way Talk** under the
panel's *Maintenance → Patches* first. The phone's microphone goes to petkit-local, which
transcodes it with `ffmpeg` and sends it to the device on your LAN. The
device's own sink (TCP 9010) is never exposed by this: the app reaches it only
through its signed-in session.

One talk per device at a time, from the app or the panel: a second is refused
and the first goes on. Half-duplex — mute the live view's sound while talking,
or the camera's microphone hears its speaker.

## Notifications

The phone app receives notifications **over its own connection to petkit-local**,
with nothing else to install or run: see [Straight to the
app](#straight-to-the-app). It can also have them pushed to it, through a
UnifiedPush distributor of your choice: see [Pushed straight to the
app](#pushed-straight-to-the-app). Nothing goes through Google or PetKit either
way. Which kinds are sent is set in the panel, **Settings → Phone app access**,
under the signed-in phones, and applies to every phone and every way they
arrive.

What can be sent, each with its own switch:

| Kind | Sent when |
|---|---|
| Toilet visit | a litter box reports a finished visit (with the pet's name when it was recognised or matched by weight) |
| Meal served | a feeder finishes a meal, or skips one because the bowl was not empty |
| Meal failed | a meal ends in an error, or nothing came out (hoppers empty, blocked outlet) |
| Device error | a device reports a fault, as an event or in its state |
| Food low | a feeder's hopper reads empty and still does ten minutes later |
| Filter, litter or consumable to replace | waste bin or tray full, litter below 20 %, fountain filter or water, N50/N60/desiccant spent, deodorizer liquid low |
| Device offline | the offline watchdog decides a device is gone (after `offline_timeout`, not on a missed poll) |

A condition is announced when it **starts**, once — a full bin is not repeated
on every report, and whatever was already true when the add-on started is not
announced at all. Each event is announced once, however often the device
retries it. Each device may send only a few notifications of one kind per
period (one error per five minutes, one food-low per hour, …), so a device that
flaps cannot flood the phone. Device offline works the same with or without
Home Assistant (`--no-ha` included): the watchdog that decides it runs either
way, and only telling Home Assistant depends on HA publishing being on.

### Pushed straight to the app

The phone app can register **its own** UnifiedPush endpoint with petkit-local
when you sign in — nothing to paste in the panel, one endpoint per phone, as
many phones as are signed in. The app picks a distributor on the phone (the
ntfy app pointed at your own ntfy server, or any other UnifiedPush
distributor), gets an endpoint from it, and hands it to petkit-local; from then
on each notification is POSTed there.

- **The kind switches above apply**, and so does the rest: each event is
  announced once, and the per-device rate limit counts it once whichever way it
  goes. The app may narrow the kinds further for its own phone.
- **The registration belongs to the phone's session.** Signing it out — from the
  app, from **Phone app access** (which shows, per phone, whether push is on and
  with which server), by a password change, or after 90 days unused — stops its
  pushes at once. An endpoint that answers "gone" (HTTP 404 or 410) three times
  in a row is dropped; the app registers again when it next opens.
- **What is sent is not a sentence but a few keys** — the kind, the device id,
  the pet id, an event code, a fault's short name and the time, e.g.
  `{"v":1,"kind":"toilet","device_id":100,"pet_id":2,"code":"10","faults":[],"ts":1763150000}`
  — so the app writes the notification itself, in the phone's language. No
  name, no text, no token, no link.
- **With ntfy as the distributor**, the endpoint is on your ntfy server, and
  petkit-local publishes to it **without a token**: give anonymous users write
  access to UnifiedPush topics, which is what ntfy's UnifiedPush documentation
  recommends (`ntfy access '*' 'up*' write-only`). The topic name in the
  endpoint is long and random, and it is what keeps others out.
- **The endpoint must be `https://`.** Plain `http://` is accepted only for a
  private address or a name that only exists at home (`ntfy`, `*.lan`,
  `*.local`, `*.home.arpa`, `*.internal`) — a self-hosted ntfy reached over the
  LAN or a VPN. An endpoint on petkit-local's own machine is refused.

### Straight to the app

The app can also keep **one connection of its own** open to petkit-local in the
background, the way a push distributor keeps one to its server, and receive
every notification over it. Nothing else is needed — no push server, no second
app on the phone, no access rule — only the app API you already reach for
everything else, through the same reverse proxy or tunnel.

- **The same notifications, decided once.** The kind switches above, the
  once-per-event rule and the per-device rate limit decide whether a
  notification is sent, once, for the pushed endpoints and this connection
  alike; they can never disagree. Each phone then keeps only the
  kinds chosen in its app, whichever way it receives them.
- **Nothing is lost to a dead zone.** petkit-local keeps the last 500
  notifications of the last 3 days (in `/data/app_notifications.json`, so a
  restart keeps them too). A phone that was offline or switched off is sent what
  it missed when it reconnects, then the rest live. A phone never receives what
  happened before it was signed in. If more was missed than is kept, the app is
  told that some are missing.
- **It stays quiet.** The connection carries notifications only, never device
  updates, and petkit-local pings it every 45 seconds — well inside the 100
  seconds after which Cloudflare drops an idle connection — so it survives a
  tunnel and costs about what a push distributor's own connection costs.
- **It belongs to the phone's session**, like everything else: signing the phone
  out (from the app, from **Phone app access**, by a password change, or after
  90 days unused) closes it at once. **Phone app access** shows, per phone,
  whether it is connected right now, or when it last was.
