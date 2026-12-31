# Network

What each kind of device needs to reach petkit-local. The list of ports is in
[Ports](../addon/DOCS.md#ports), and sending a device here in the first place is in
[Connect a device](connect-a-device.md).

## T3, T4 and D4: one DNS record

These three stay on HTTP, and need one DNS record for it. Their
firmware ignores the broker address it is given and builds one from its MQTT
product key, `<productKey>.iot-as-mqtt.eu-central-1.aliyuncs.com`, and it
trusts no certificate but the one compiled into it. So this app cannot be
their broker. With `esp32_http_only` on (the default) they are handed the key
`petkit-local-http`; point its name at an address that refuses the
connection:

```
petkit-local-http.iot-as-mqtt.eu-central-1.aliyuncs.com  →  127.0.0.1
```

With that refused, the device retries for about a minute, then polls the HTTP
heartbeat for good, and commands reach it there within one poll (~10 s).
**Without the record the name still resolves**, because Aliyun answers every
name under that domain, and the device tries to log in to PetKit's real
broker instead. This applies whether the device was redirected by DNS or
provisioned over Bluetooth.

**To put them on MQTT instead, patch the firmware** (Maintenance → Patches — see
[Firmware](firmware.md#patching-a-t3-t4-or-d4)). A patched device trusts a
certificate this app holds, so it no longer needs the refuse trick: every
patched device is handed the key `petkit-local-mqtt`, and you point that one
name at the HA host rather than at `127.0.0.1`:

```
petkit-local-mqtt.iot-as-mqtt.eu-central-1.aliyuncs.com  →  <HA host>
```

The broker then answers to it, and the device switches to MQTT. The two
records are all the DNS any number of these devices need. HTTP stays the
bootstrap and the fallback either way, so the HTTP record above is what every
unpatched device needs and is the right default.

## Models with a camera, and the W7H

**Linux models** (T5/T6/T7/D4H/D4SH/W7H) enforce HTTPS, so a DNS override alone
will not do; use BLE provisioning, which sidesteps HTTPS entirely. They also
compile the cloud's CA into `ctrl` and so will not trust any other MQTT broker
until it is patched — the panel's **Maintenance → Patches** page does that.

Those models are not all the same CPU: W7H is ARM, the rest are Ingenic MIPS.
The patchers that only move files — CA Certificate and Local Camera Streaming —
work on either. MQTT TLS Bypass and Local Storage rewrite machine code, and
Persistent SSH installs a prebuilt binary, so those three are MIPS-only for now
and the page says so per patch rather than hiding itself.

## Proxy mode when DNS is redirected

Redirecting a name redirects it for this app too, so **proxy mode then
reaches itself instead of the cloud**. It notices and stops forwarding rather
than serving you its own reply labelled as PetKit's. To use proxy mode on such a
network, set *DNS for upstream lookups* (Settings → PetKit cloud) to a resolver that still answers
truthfully — that setting is used for finding the upstream server and nothing
else.

## Remapping a port

Remapping a port is honoured where it can be: the host port `80/tcp` is
published on goes into the address devices are handed, and the same for the
bucket on `9000/tcp`. Two cannot follow. A device redirected by DNS dials port
80 with nothing to tell it otherwise, and the MQTT port comes from the
firmware's own build — so leave `80` and `443` alone unless you know which of
your devices is provisioned with what.

The device-facing broker is a *separate* broker from
Home Assistant's. Its plain listener is unmapped by default, so it cannot clash
with the Mosquitto app.

## Opening the panel on port 8099

**It has no login there.** The sidebar entry goes through
Ingress and is authenticated by Home Assistant; port 8099 is the same
application without that check, which is why it is unmapped by default. Map it
only if you want to `curl` the JSON API while debugging.

It answers under an IP address, a home name (`nas`, `*.local`, `*.lan`,
`*.home.arpa`, `*.internal`, `*.home`, `*.localdomain`) and the host of
`api_url`. Any other name is refused, because a web site can make its own name
point at your panel and use it through your browser. If you open the panel under
a name of your own, put it in `panel_hosts` (`--panel-hosts` or
`PETKIT_PANEL_HOSTS` outside Home Assistant, separated by commas).

## The other ports nothing protects

Port 9000 accepts uploads without authentication — it stands in for
Aliyun OSS, whose credentials this app issues to the device itself.

[SECURITY.md](../SECURITY.md) says what each port gives away, and to whom.
