# Camera

Apply **Local Camera Streaming** and the bundled go2rtc republishes the
feed as RTSP. The address appears on the device's **Camera** tab in the panel and as the
`Camera Stream URL` sensor — copy it from one of those rather than typing it,
because the hostname depends on how this was installed. Paste it into a
**Generic Camera** in Home Assistant.

![A device's Camera tab, with the address to copy](../assets/panel-camera.png)

Worth knowing:

- **Do not give Home Assistant the device's own `http://…/main.flv` address.**
  HA opens a stream URL with PyAV, and that one segfaults libav and restarts the
  whole of Home Assistant. The device addresses are listed for VLC and your own
  tooling; go2rtc is there to stand between HA and the device.
- **The device is only streamed from while somebody is watching.** go2rtc dials
  it on the first viewer and drops the connection after the last one leaves, so
  however many people watch, the device sees one connection.
- **It wants a few seconds between connections.** Reopening the stream the
  instant it was closed can fail once; waiting a moment and retrying works. That
  is the device, not go2rtc — it behaves the same when opened directly.
- **A YumShare Dual-Hopper 2 is read through petkit-local itself.** Its camera
  serves one client at a time, and a client that hangs up normally locks it for
  15–20 minutes. petkit-local holds that one connection for go2rtc, resets it
  when the last viewer leaves (which does not lock it), and retries a camera
  that does not answer at once, so the first viewer can wait up to half a
  minute. Avoid opening that device's own `http://…` addresses in VLC or
  anything else: hanging up from there locks it all the same.

  Its camera program also keeps memory for every connection it was ever given,
  and after some 370 of them it serves no video at all. Local Camera Streaming
  adds a loop to the feeder's startup script that restarts this one program
  before it gets there, without restarting the feeder. If you applied the patch
  with 2.7.0 or older, press **Apply** again to add it. Not yet seen at work on
  a real feeder: the loop itself is tested, what the feeder does when its camera
  program is replaced is not. The worst seen so far is the feeder restarting by
  itself, which also brings the picture back.

There is no snapshot URL: the device answers every path with the same video
stream, so the MQTT camera entity stays empty and the sensor carries the URL
instead.

## Live view and talk over WebRTC

RTSP is what Home Assistant's Generic Camera reads, and it is a couple of
seconds behind. The bundled go2rtc can also serve WebRTC — sub-second, with
sound — and carry the viewer's microphone back to the device's speaker.
**All of it is off until you turn it on**, and each step opens something:

1. **Map `8555/tcp` and `8555/udp`** (*Network*, any free host port) and
   restart. go2rtc then listens for WebRTC media and announces the Home
   Assistant host and that port to browsers. From then on it also asks a
   public STUN server (`stun.cloudflare.com`) for its public address — the one
   thing in this feature that leaves your network.
2. **Apply Two-Way Talk** under *Maintenance → Patches* for a device you want to talk
   through. Its stream then gets a microphone track: go2rtc hands the audio to
   an `ffmpeg` in this container, which sends it to the device.
3. **A player.** The panel's own **Talk** button on a camera's page needs
   neither of the steps above (only the patcher): it sends the browser's
   microphone through the panel, about a second behind, and needs a desktop
   browser on an HTTPS page. Its **Watch live** button needs no step either,
   but does not use WebRTC: it is a second or two behind.
   Home Assistant's camera card has no microphone button either, so the
   consumer is the **WebRTC Camera** integration (HACS), and it needs go2rtc's
   API: set `go2rtc_api_password`, map `1984/tcp`, restart, add the
   integration with `http://petkit:<password>@<HA host>:1984`, and use a card
   with `url: "<the device's PetKit id>"` and `media: video,audio,microphone`.

**What the published API is.** Anyone who can reach port 1984 and knows the
password can list the streams (the list shows each camera's LAN address),
watch and listen to every camera, speak through every patched one, and add
streams of their own for go2rtc to connect to. It is basic auth over plain
HTTP, so the password crosses your LAN in the clear: use one you use nowhere
else. What it cannot do is reconfigure or restart go2rtc or run a command:
only the endpoints needed to list and play a stream are served on a published
API, and go2rtc refuses a command (`exec:`) source that arrives over it.
Without the option, or without the mapping, the API stays on loopback.

The panel also proxies the play-only part of that API under `/api/stream/`,
for a player on the panel's own origin. It is behind Ingress like the rest of
the panel — and, like the rest of the panel, open to your LAN if you map
port 8099.

Outside the add-on (docker compose, a bare process) there is no port mapping
to read, so WebRTC is turned on with `--webrtc-candidate <host>:<port>`, or
`--webrtc-candidate auto` when the container has a LAN address of its own.

## WebRTC from outside the LAN

On the LAN a browser reaches go2rtc's WebRTC port directly. From outside —
a phone on mobile data, Home Assistant behind your reverse proxy — it cannot:
go2rtc announces the LAN address, plus whatever public address and *random
port* your router mapped for its STUN lookup, and that mapping is good for the
STUN server only. WebRTC then fails, the card falls back to a mode without
WebRTC, and anything that needs it is gone: two-way talk and sub-second
latency. Video alone still works, which is what makes this look like "sound is
broken off Wi-Fi".

Two steps fix it. Forward the host port you mapped for `8555/udp` and
`8555/tcp` on your router to the Home Assistant host (say 8565 → 8565). Then
announce it:

```yaml
go2rtc_webrtc_candidates:
  - "stun:8565"             # dynamic public address: ask STUN, use this port
  # - "home.example.org:8565"  # or a name / static address
```

The LAN address stays first in the list, so viewers at home keep the direct
route. The option takes go2rtc's own candidate syntax verbatim. Forwarding
that port puts go2rtc's WebRTC listener on the internet: it serves nobody
without the signalling, which stays behind Home Assistant or the API password,
but it is a listener you did not have before.

A relay is the alternative to forwarding a port. If `turn.json` exists in the
add-on's data directory with a Cloudflare TURN key (`{"key_id": "...",
"api_token": "..."}`), the panel's `/api/turn` mints one-hour relay credentials
from it for a player to use. The token itself is never sent to a browser; the
credentials are, to anyone who can open the panel.
