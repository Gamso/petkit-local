# Proxy mode and capture

The tools for adding a model petkit-local does not know, or for finding out why one
misbehaves. Both are off by default, and are set in the panel only.

## Proxy mode

Turn it on under **Settings → PetKit cloud**.

![Settings, PetKit cloud: proxy mode and what it blocks](../assets/panel-proxy-mode.png)

Proxy mode forwards every request to the real PetKit API and answers the device with the
cloud's own reply, so both the payloads and the firmware's reaction to them are observable. Shell
commands, firmware pushes, credentials and anything else that would hand the device back to PetKit
are stripped on the way through — matched by content, not by endpoint, so a hostile field is caught
on an endpoint nobody expected it on.

### Keep online in PetKit's app

An opt-in switch, **Keep online in PetKit's app**, keeps a
device that moved to local MQTT showing as online in the official app: it sends PetKit the HTTP
heartbeat the device no longer sends, in its name and signed with its real credentials, but only
when the device itself is active on the local broker and at most every 30 s. PetKit's reply is
never passed on — though PetKit may then send commands through the upstream MQTT bridge, under the
same guards.

### Whose pets the camera recognises

With proxy mode on, a camera can be given PetKit's pets or petkit-local's: see
[Pets](pets.md#recognition-by-the-camera).

## Recording the traffic

Turning on **Record all traffic to files**, under **Maintenance → Live traffic**,
records raw payloads to `/data/capture/*.jsonl`. That is the single most useful
thing to attach when something is wrong for a device model this project has not
verified — see [Supported devices](supported-devices.md) for which those are.

![Maintenance, Live traffic: the messages as they come, and the recording below](../assets/panel-capture.png)

It stops by itself after 24 hours or at 500 MB, whichever comes first. Both can
be changed next to the switch, up to "Never" and "No limit". The time goes on
counting through a restart. Stopping deletes nothing: delete the files yourself,
on the same page, once you no longer need them.

**⚠ Read a capture before you post it.** A capture is a verbatim recording of
everything the device said and was told; nothing in it is filtered, because it
is only useful if it is exact. Any of these files can contain your **Wi-Fi
SSID**, LAN addresses, the device serial and its signing secret, and if proxy
mode was on, `proxy_http.jsonl` and `proxy_mqtt.jsonl` also carry the full
exchanges with PetKit **including your account credentials**. Attach only what
the question needs.

## The other tools

- **The device's own debug log** — the firmware uploads `devRun.log` here instead of to PetKit.
- **On-device patchers**: MQTT certificate bypass, local media storage, CA trust, local camera
  streaming, persistent SSH. Each checks the binary really is a MIPS executable and that the device
  has room, before writing anything.
- **Human-readable event decoding.** Six protocol namespaces, each code carrying its meaning, its
  evidence grade and the firmware function behind it — so the panel can explain an event instead of
  printing a number.

[ARCHITECTURE.md](../ARCHITECTURE.md) maps the packages and follows a device request
through them.
