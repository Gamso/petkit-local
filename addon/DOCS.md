# PetKit Local

Local cloud replacement for PetKit devices, packaged as a Home Assistant app.
Your PetKit litter boxes, feeders, fountains and Bluetooth accessories talk to this app
instead of PetKit's servers; entities appear in Home Assistant via MQTT
discovery. Nothing leaves your network.

```
PetKit device ──HTTP───► petkit-local ──MQTT discovery──► Home Assistant
              ──MQTT──►  embedded broker ──bridge──►
              ──HTTPS─►  media bucket ──decrypt/remux──► /media/petkit
```

## Documentation

This page has what the app's settings need: its options and its ports. The rest is on GitHub:

| Page | About |
|---|---|
| [Install](https://github.com/Gamso/petkit-local/blob/main/docs/install.md) | Home Assistant app, Docker, or from source |
| [Supported devices](https://github.com/Gamso/petkit-local/blob/main/docs/supported-devices.md) | which models work, and how far each was checked |
| [Connect a device](https://github.com/Gamso/petkit-local/blob/main/docs/connect-a-device.md) | over Bluetooth or by DNS, keeping its settings |
| [Network](https://github.com/Gamso/petkit-local/blob/main/docs/network.md) | DNS records, MQTT, and the ports nothing protects |
| [Camera](https://github.com/Gamso/petkit-local/blob/main/docs/camera.md) | in Home Assistant, WebRTC, live view and talk |
| [The phone app](https://github.com/Gamso/petkit-local/blob/main/docs/phone-app.md) | password, reverse proxy, notifications |
| [Pets](https://github.com/Gamso/petkit-local/blob/main/docs/pets.md) | recognition by face and by weight |
| [The server's own Bluetooth](https://github.com/Gamso/petkit-local/blob/main/docs/bluetooth.md) | reading a CTW3 fountain without a phone |
| [Firmware](https://github.com/Gamso/petkit-local/blob/main/docs/firmware.md) | patching a T3, T4 or D4, and checking for updates |
| [Proxy mode and capture](https://github.com/Gamso/petkit-local/blob/main/docs/proxy-mode.md) | for a model that is not supported yet |
| [Troubleshooting](https://github.com/Gamso/petkit-local/blob/main/docs/troubleshooting.md) | common problems, T4 calibration, getting help |
| [The app API](https://github.com/Gamso/petkit-local/blob/main/docs/app-api.md) | for whoever writes a client |

## Requirements

- A broker for the **MQTT** integration, so entities can be published. With the
  Mosquitto app the credentials come from the Supervisor and there is nothing
  to configure. With any other broker — one on your LAN, or in another
  container — **set `ha_mqtt_host` in Options**, plus `ha_mqtt_user` and
  `ha_mqtt_pass` if it needs them. Nothing warns you if you skip this: the
  device side works, the panel works, and Home Assistant simply never sees a
  single entity.
- A way to point the device at this app. BLE provisioning works on every
  model; ESP32 models can also be redirected by DNS. See
  [Connect a device](https://github.com/Gamso/petkit-local/blob/main/docs/connect-a-device.md).

## Installation

1. **Settings → Apps → Install app → ⋮ → Repositories**, add this repository's URL,
   then install **PetKit Local**. (Older Home Assistant releases call the same
   place *Settings → Add-ons → Add-on Store*.)
2. Configure the options (below) and start it.
3. Redirect your device to the app, then power-cycle it. It registers itself
   and its entities show up in Home Assistant.

## Options

| Option | Default | Description |
|--------|---------|-------------|
| `api_url` | *(empty = auto)* | URL the device is told to use for the HTTP API. **Leave empty to auto-detect the HA host's LAN IP** (recommended — embedded PetKit devices can't resolve mDNS `.local`). Override only for a specific address/port, e.g. `http://<ha-host-ip>/6/`. A `.local` value is ignored in favour of the detected IP. |
| `bucket_endpoint` | *(empty)* | Where devices upload photos and video. Empty derives it from the host IP and the port `9000/tcp` is published on. Set it when uploads must go through a different hostname, port or TLS-terminating proxy. |
| `ha_mqtt_host` | *(empty)* | **Your Home Assistant MQTT broker**, so entities can be published to HA. Auto-detected if you run the Mosquitto app; otherwise set it (an external broker's hostname or IP). Leave empty to skip HA publishing entirely — the device side still works. |
| `ha_mqtt_port` | `1883` | HA MQTT broker port. |
| `ha_mqtt_user` / `ha_mqtt_pass` | *(empty)* | HA MQTT broker credentials (leave empty for anonymous). |
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `offline_timeout` | `180` | Seconds without contact before a device is shown unavailable. |
| `mqtt_tls` | `true` | Add a TLS listener to the device-facing broker (self-signed, generated on first start). |
| `mqtt_tls_port` | `443` | Port for that listener. Change this and the matching port mapping together if your device dials a different one. |
| `mqtt_strict_auth` | `false` | Enforce the Aliyun HMAC signature, and refuse any client that is not a known device. Off by default so a signature nuance cannot lock a device out. |
| `esp32_http_only` | `true` | Keep the T3, T4 and D4 on the HTTP heartbeat. They cannot use this broker unless reflashed, and need one DNS record for this — see [Network](https://github.com/Gamso/petkit-local/blob/main/docs/network.md). Turn it off only for a reflashed device whose own broker name is pointed here. |
| `go2rtc_api_password` | *(empty)* | Publishes the bundled go2rtc's HTTP API on `1984/tcp` (map that port too) behind basic auth, user `petkit`, for the **WebRTC Camera** integration (HACS). Empty keeps the API inside the container — see [Live view and talk over WebRTC](https://github.com/Gamso/petkit-local/blob/main/docs/camera.md#live-view-and-talk-over-webrtc) for what it opens. |
| `go2rtc_webrtc_candidates` | `[]` | WebRTC addresses announced after the LAN one, for viewers outside your LAN — see [WebRTC from outside the LAN](https://github.com/Gamso/petkit-local/blob/main/docs/camera.md#webrtc-from-outside-the-lan). |
| `panel_hosts` | `[]` | Public names the panel answers under when you open port 8099 through your own reverse proxy, such as `panel.example.org`. The sidebar, an IP address and home names (`nas`, `nas.local`, `*.lan`) need nothing here. |

Payload capture and proxy mode are **not** options here. Both are things you turn on
while watching a device, so they live in the panel (**Settings** for proxy mode,
**Maintenance → Live traffic** for the capture), take effect immediately, and persist to `/data/settings_overrides.json`.

## Ports

| Container port | Default host port | Purpose |
|------|------|---------|
| `80` | `80` | Device HTTP API. ESP32 models want it here: a T4 provisioned with `:8080` reaches Wi-Fi and then fails to connect to the server, and one redirected by DNS dials 80 with nowhere to tell it otherwise. |
| `443` | `443` | Device MQTT over TLS. |
| `1883` | *(unmapped)* | Plain MQTT listener, internal to this app. Map it only if a device connects in plaintext. |
| `9000` | `9000` | Media upload bucket the device PUTs photos and videos to. |
| `8099` | *(unmapped)* | The web panel over plain HTTP, **no authentication**. Ingress proxies this internally. |
| `8097` | *(unmapped)* | The phone app API (`/app/v1` only). **Authenticated by its own password**, and closed until one is set. Map it for your reverse proxy or tunnel — see [The phone app](https://github.com/Gamso/petkit-local/blob/main/docs/phone-app.md). |
| `8554` | *(unmapped)* | Camera RTSP from the bundled go2rtc. Home Assistant reaches it over the internal network, so map it only to watch the stream from elsewhere on the LAN — and note 8554 clashes with the go2rtc app. |
| `8555` tcp + udp | *(unmapped)* | WebRTC media from the bundled go2rtc. Unmapped, WebRTC is off and go2rtc does not listen on it. Map both to any free host port to turn it on (8555 itself is taken on a host that runs Frigate). No authentication of its own: a viewer needs the signalling first, which only the panel and the go2rtc API hand out. |
| `1984` | *(unmapped)* | go2rtc's HTTP API. Served on this port only when it is mapped **and** `go2rtc_api_password` is set; otherwise it stays on loopback inside the container whatever is mapped. Basic auth over plain HTTP. |

Leave `80` and `443` alone unless you know which of your devices is told which port:
[Remapping a port](https://github.com/Gamso/petkit-local/blob/main/docs/network.md#remapping-a-port) says why. The device-facing MQTT broker
is separate from Home Assistant's, and does not clash with the Mosquitto app.

**The panel has no login of its own on port 8099.** The sidebar entry goes through Home
Assistant, which checks who you are; port 8099 is the same page without that check. Read
[Opening the panel on port 8099](https://github.com/Gamso/petkit-local/blob/main/docs/network.md#opening-the-panel-on-port-8099) before you
map it.

## Getting help

[Troubleshooting](https://github.com/Gamso/petkit-local/blob/main/docs/troubleshooting.md) covers the common problems. Otherwise,
[open an issue](https://github.com/Gamso/petkit-local/issues).
