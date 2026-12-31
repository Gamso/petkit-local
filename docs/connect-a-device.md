# Connect a device

A device only ever talks to the address it was given when its Wi-Fi was set up, so it
has to be sent here instead of to PetKit. This is the real work of setting the project
up; everything else configures itself.

| Your device | How |
|---|---|
| any model with Bluetooth | [**Devices → Add a device**](#over-bluetooth), from a browser |
| the same, with no HTTPS or no browser near the device | [one command](#without-a-browser) |
| Pura X, Pura Max, or a feeder without a camera | also [by DNS](#by-dns) |
| a fountain or Pura Air with no Wi-Fi | pair it from the page of the device that relays it: see [Supported devices](supported-devices.md#bluetooth-only) |

**Moving a device that already works with PetKit's app?** [Bring its settings
over](#keep-its-settings-and-schedules) first. Then power-cycle it once it is redirected:
it registers itself.

## Over Bluetooth

![The Add a device page](../assets/panel-add-device.png)

**Devices → Add a device** hands a device its Wi-Fi credentials, a custom `apiServers`
URL and a timezone — which is the only way a device ever gets one, so a box
provisioned without it stamps UTC onto its video until it is re-provisioned.

Web Bluetooth only runs on a **secure page**, so this needs Home Assistant served
over HTTPS with a certificate your browser trusts (a reverse proxy, or Home
Assistant's own TLS). With one in place it works from the sidebar as usual,
Ingress included. A localhost proxy on the computer with Bluetooth is another
secure context. petkit-local does not open an HTTPS port of its own with a self-signed
certificate: that would publish the whole panel to your network again.

Chrome or Edge only, on desktop or Android. Firefox, Safari and iOS have no Web
Bluetooth at all.

## Without a browser

A command does the same from any computer with Bluetooth near the device, over a
plain-HTTP panel or on a server with no screen. **Add a device** writes it for you
under *With one command*. It needs Python 3.10 or newer and one file, which that page
downloads,
[`ble_provision.py`](https://github.com/Gamso/petkit-local/blob/main/addon/petkit_local/ble_provision.py),
copied to that computer:

```sh
pip install bleak
python3 ble_provision.py --scan-only
python3 ble_provision.py --ssid MyWifi --server http://192.168.1.10/6/
```

Put the device in pairing mode first. The first run lists what it finds and
changes nothing; the second asks for the Wi-Fi password and sets the device up.
`--server` is the **apiServers URL** shown under **Add a device**, with an address
the device can reach. The clock offset is this computer's unless `--tz` says
otherwise. On Windows, add `--zone Europe/Paris` (yours) to name the time zone too.

## By DNS

**ESP32 models** — Pura X, Pura Max and the feeders without a camera — talk plain HTTP, so
redirecting PetKit's server name to this machine is enough. There is no one name to
redirect: it is whichever of PetKit's regional servers the app gave your device. Your DNS
server's query log will name it, or redirect every PetKit domain and be done.

DNS only changes where a *name* resolves, not the port. A factory device dials port 80, so
**petkit-local has to be reachable on port 80**, as it is by default. A device set up over
Bluetooth is told the port, so remapping `80/tcp` works for that one.

**Linux models** — Purobot, YumShare, EverSweet Ultra AI — enforce HTTPS, so DNS alone will
not do. Use Bluetooth, which sidesteps HTTPS entirely.

Both kinds may need one more step before they use MQTT: see [Network](network.md).

## Keep its settings and schedules

A device moved here keeps its settings and schedules only if this app already
has them when it first asks. A litter box reads its whole settings block at boot
and adopts what it is served, so an unknown device gets this app's defaults; a
feeder that fetches an empty schedule stops feeding. **Import first, then
redirect the device.**

**Settings → Import configuration** takes a JSON file of PetKit's own replies to
each device, keyed by the endpoint that produced them, with or without their
`{"result": ...}` wrapper — what a capture of the device talking to PetKit
holds:

```json
{"devices": [
  {"type": "t4",
   "dev_signup":         {"result": {"id": 300000001, "sn": "...", "mac": "...", "secret": "..."}},
   "dev_device_info":    {"result": {"id": 300000001, "settings": {"...": "..."}}},
   "dev_schedule_get":   {"result": [{"id": 1, "time": 480, "type": 0, "repeats": "1,2,3,4,5,6,7"}]},
   "dev_multi_config":   {"result": {"lightMultiRange": "{\"lightMultiRange\":[[0,1440]]}"}},
   "dev_k3_device_info": {"result": {"k3Config": {"config": {}}, "k3Device": {"id": 2, "mac": "...", "secret": "..."}}}},
  {"type": "d4",
   "dev_signup":   {"result": {"id": 300000002, "settings": {"factor": 10}}},
   "dev_feed_get": {"result": {"schedule": [{"re": "1,2,3,4,5,6,7", "it": [{"id": "n_23400", "t": 23400, "a": 10}]}]}}}
]}
```

Any reply may be left out. The device is created if it has not registered yet,
and an existing one adopts the imported values. `dev_signup`'s `secret` is kept
too, so the device is handed back the signing secret it already has. A Pura
Air in `dev_k3_device_info` (or `dev_device_info`'s `k3Device`) is paired to
its parent. The same import is `POST /api/import` on the panel's port.
