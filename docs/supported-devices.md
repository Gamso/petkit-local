# Supported devices

## Confirmed working

Somebody has run one of these against this and said what happened. Every
other model below is inference until the same is true of it.

| Product | Codename | Camera | On-device AI |
|---|---|---|---|
| Purobot Max Pro 2 | T5 | ✅ | ✅ |
| Purobot Ultra | T6 | ✅ | ✅ |
| Pura Max, Pura Max 2 | T4 | — | — |
| EverSweet Ultra AI | W7H | ✅ | ✅ |
| EverSweet Max Cordless, EverSweet Max 2 | CTW3 † | — | — |
| YumShare Dual-Hopper | D4SH | ✅ | — |
| YumShare Dual-Hopper 2 | D4SH | ✅ | ✅ |
| Fresh Element Solo | D4 | — | — |
| Fresh Element Gemini | D4S | — | — |
| Pura Air smart spray | K3 † | — | — |

Confirmed is not the same as complete: there can still be bugs, and features that are missing.

**Pura Max (T4) and Fresh Element Solo (D4)** work over HTTP as they are, and over MQTT once
their firmware is patched from **Maintenance → Patches** (see [Firmware](firmware.md)). Both
have been patched and run that way; the Pura X (T3) has not.

**Fresh Element Gemini (D4S)** was tested on firmware 1.198 with the default
`mqtt_tls: true`. It uses HTTP heartbeats for state and commands; no device MQTT
session was observed. A one-portion command to hopper 1 dispensed food, but
the completion event reported zero in both `real_amount` fields. Treat reported
dispense quantities as unverified on this model. Disabling `mqtt_tls` caused a
signup loop after one restart, so leave it enabled.

**EverSweet Max (CTW3).** Both generations share the codename CTW3, and nothing either one sends tells
them apart: say which one yours is in the **Model** card of its panel on the Devices tab. It is
shown as an EverSweet Max Cordless until you do.

Unplugged, a CTW3 runs its own battery mode: its **Flow Mode** then reads *battery* in the panel
and the phone app (unknown in Home Assistant, whose select can only show what it offers) and
**Battery Mode** turns on. Normal and Smart — PetKit's Continuous and Intermittent — are refused
until it is plugged in again, as PetKit's app refuses them; Pause and the battery working and sleep
times can still be set. Read from PetKit's app, not yet seen on an unplugged fountain here.

## Should work

Same firmware family, and the protocol was verified against their firmware — but
nobody has run one.

| Product | Codename | Camera | On-device AI |
|---|---|---|---|
| Purobot Crystal Duo | T7 | ✅ | ✅ |
| EverSweet 3 Pro | W5 † — also W5C, W5N | — | — |
| EverSweet | W4 † — also W4X, W4X UVC | — | — |
| EverSweet Solo 2 | CTW2 † | — | — |

## Supported, not tested

Entity definitions exist and should be close, but most come from
[pypetkitapi](https://github.com/Jezza34000/py-petkit-api), a client of PetKit's *cloud* API — whose
field names are not always the device's. Expect the common things to work and the occasional entity
to sit at "unknown".

| Product | Codename | Camera | On-device AI |
|---|---|---|---|
| Pura X | T3 | — | — |
| YumShare Solo | D4H | ✅ | — |
| YumShare Solo 2 | D4H | ✅ | ✅ |
| Feeder D3 | D3 | — | — |
| Feeder / Feeder Mini | feeder, feedermini ‡ | — | — |
| Pura Air smart spray | K2 † | — | — |

## Bluetooth only

**†** These have no Wi-Fi. A mains-powered litter box or feeder relays for them, so no parent
nearby means no data. Pair them from the **Devices** tab, on the panel of the device that will
relay — a parent discovers nothing, it asks the cloud what to scan for. That scan number has been
read off a real pairing for the W5 and the CTW3 only; for the rest it is borrowed from their product
line. If one never reports, that number is the first thing to change — **Scan type** under Advanced
— and please say which value worked. Variants sharing a row speak one protocol and pair as the row's
codename.

**Nothing to relay through?** Then this cannot reach a fountain at all — use
**[aavdberg/ha-petkit](https://github.com/aavdberg/ha-petkit)** instead, which talks to these models
over Bluetooth from Home Assistant itself, with no parent involved.

## No Bluetooth

**‡** So **Add a device** cannot reach one — DNS redirect only. And its
signup carries no id and no serial, which this add-on has no way to mint, so a factory-fresh feeder
might be refused before it gets anywhere. Nobody has run one.

## Not listed

It should still work with [proxy mode](proxy-mode.md) on — every request is forwarded to
PetKit and the device gets the real cloud's answer, so it keeps behaving normally while everything
it says is recorded. That recording is exactly what is needed to add it properly; see
[CONTRIBUTING.md](../CONTRIBUTING.md).
