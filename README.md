# PetKit Local

**Your PetKit litter box, feeder or fountain, without PetKit's cloud.**

PetKit's devices send everything through PetKit's servers: the history, the notifications, and the
video from inside your home. petkit-local stands in for those servers on your own machine. Your
devices behave the same, but what they record stays with you. It works with the internet unplugged,
with or without Home Assistant.

![The Timeline: one card per visit, with the cat, the duration, the weight and the clip](assets/panel-timeline.png)

<sub>An invented home: the cats in these screenshots are drawings.</sub>

## ✨ What it does

- **A timeline of every visit and meal**, with its video, its photos and which cat it was.
- **Recordings on your own disk**, decrypted and sorted by device and day.
- **Tells your cats apart**, by face on the camera itself, or by weight.
- **Live view and two-way talk** on the models with a camera.
- **Every button, setting and feeding plan** in the panel, Home Assistant or your phone.
- **An [Android app](https://github.com/Gamso/petkit-local-android)** with notifications that go
  through neither Google nor PetKit.
- **Bluetooth fountains and the Pura Air**, through the litter box or feeder next to them.
- **One container.** No database server, no queue, no account to create.

<details>
<summary><b>📸 More screenshots</b></summary>

<br>

**A device.** What it is doing now, its everyday controls, its settings and its schedule.

![A device's page](assets/panel-devices.png)

**Pets.** Meals, visits and weight for each cat, and the photos the camera recognises it by.

![The Pets page](assets/panel-pets.png)

**Maintenance.** The patches that keep a device on your network, each applied and undone from here.

![The Patches page](assets/panel-patchers.png)

</details>

## 🚀 Get started

1. **[Check that your model is supported.](docs/supported-devices.md)**
2. **[Install petkit-local](docs/install.md)**: a Home Assistant app, or `docker compose up -d`.
3. **[Connect your device](docs/connect-a-device.md)**, over Bluetooth from the browser. This is the
   real work of setting it up.

The panel has **no login of its own** outside Home Assistant: keep it on your network. For access
from outside, use [the phone app](docs/phone-app.md), which has one.

## 🐈 Supported devices

| | Confirmed by an owner | Not confirmed yet |
|---|---|---|
| **Litter boxes** | Purobot Max Pro 2, Purobot Ultra, Pura Max, Pura Max 2 | Purobot Crystal Duo, Pura X |
| **Feeders** | YumShare Dual-Hopper, YumShare Dual-Hopper 2, Fresh Element Solo, Fresh Element Gemini | YumShare Solo, YumShare Solo 2, Feeder D3, Feeder, Feeder Mini |
| **Fountains** | EverSweet Ultra AI, EverSweet Max Cordless, EverSweet Max 2 | EverSweet 3 Pro, EverSweet, EverSweet Solo 2 |
| **Smart sprays** | Pura Air (K3) | Pura Air (K2) |

[Supported devices](docs/supported-devices.md) has the details: what was tested, which ones need
another device next to them, and what to do with a model that is not listed.

## 📚 Documentation

| Page | About |
|---|---|
| [Install](docs/install.md) | Home Assistant app, Docker, or from source |
| [Supported devices](docs/supported-devices.md) | which models work, and how far each was checked |
| [Connect a device](docs/connect-a-device.md) | over Bluetooth or by DNS, keeping its settings |
| [Network](docs/network.md) | DNS records, MQTT, and the ports nothing protects |
| [Camera](docs/camera.md) | in Home Assistant, WebRTC, live view and talk |
| [The phone app](docs/phone-app.md) | password, reverse proxy, notifications |
| [Pets](docs/pets.md) | recognition by face and by weight |
| [The server's own Bluetooth](docs/bluetooth.md) | reading a CTW3 fountain without a phone |
| [Firmware](docs/firmware.md) | patching a T3, T4 or D4, and checking for updates |
| [Proxy mode and capture](docs/proxy-mode.md) | for a model that is not supported yet |
| [Troubleshooting](docs/troubleshooting.md) | common problems, T4 calibration, getting help |
| [The app API](docs/app-api.md) | for whoever writes a client |

[addon/DOCS.md](addon/DOCS.md) lists every option and port.

## 🙌 Contributing

**A report that your model works is worth opening an issue for.** Few models have been
run by somebody who said so, and everything else is inference until an owner says otherwise.

Captures from a model doing something unexplained, new codenames and entity fixes are all welcome
too. [CONTRIBUTING.md](CONTRIBUTING.md) covers what each involves, how to develop against this
without a device, what is easy to break, and — read this before attaching a capture — what a capture
records about your network and your PetKit account.

## 🍴 This fork

This continues [alex-so-3/petkit-local](https://github.com/alex-so-3/petkit-local) from its 2.1.0
release (August 2026). Versions 2.1.1 to 2.2.x were June's fork (since deleted, its changes kept
here); 2.3.0 onward are published from here as `ghcr.io/gamso/petkit-local`. Issues about this fork
belong here, not upstream. What changed since is in the [changelog](addon/CHANGELOG.md), including the
upstream pull requests merged or adapted (alex-so-3/petkit-local #26 to #32, #39 to #43 and #60).

## 🤖 Is this project another vibecoded AI slop?

<details>
<summary><b>Yes, it is.</b></summary>

<br>

Most of the code was written with an LLM. Saying so up front seems better than letting you work it
out on your own later.

The scope is the reason, and so is the hurry. A fake cloud, an MQTT broker, a media pipeline, ten
entity platforms, a web panel, on-device patchers: more than I would have got through alone in my
spare time, and I wanted my litter box off a Chinese cloud sooner than that would have taken. It has
a camera and a microphone pointed into my flat.

What matters more is the part it did not do. It wrote code; it did not decide what the protocol
means. That came from packet captures off my own litter box and from strings and functions in the
firmware, and where those two sources disagree the code says so rather than quietly picking one.
`events/codes.py` grades every protocol fact by what backs it: confirmed, inferred, unverified,
conflicted.

Where something is still a guess it says so. The [device tables](docs/supported-devices.md) say which models somebody has
actually run and how far they got, and the rest is a longer list I cannot vouch for.

If the code is confidently wrong somewhere, that is a bug and I want the issue. Contributions are
welcome however you write them, LLM-assisted or not. What counts is whether it is right about the
device, and that you can point at what convinced you: a capture, a firmware string, your own box. If
you would rather not run LLM-assisted software on your network, that is fair and I will not try to
talk you out of it.

</details>

## 🙇 Credits

Several projects published reverse engineering that saved a great deal of time here. This is an
independent implementation and no code was copied from any of them, but they answered questions that
would otherwise have had to be answered from scratch:

- **[dwyschka/localkit](https://github.com/dwyschka/localkit)** and its
  [MQTT broker](https://github.com/dwyschka/localkit-broker) — the original local PetKit cloud
  replacement, in PHP. Which endpoints a device calls, what shape it expects back, how the MQTT
  topics are laid out and how a BLE accessory is proxied were all first worked out and published by
  Daniel. Documentation at [localkit.io](https://localkit.io/).
- **[Jezza34000/homeassistant_petkit](https://github.com/Jezza34000/homeassistant_petkit)** and
  **[pypetkitapi](https://github.com/Jezza34000/py-petkit-api)** (both MIT) — the Home Assistant
  entity definitions, device groupings and value mappings started from this integration and its data
  models.
- **[aavdberg/ha-petkit](https://github.com/aavdberg/ha-petkit)** (MIT) — the Bluetooth accessories.
  It reaches a fountain the other way round, straight from Home Assistant instead of through a
  relay, which means every command layout in it has been exercised on real hardware. Its CTW3 work
  settled the mode frame here, found a length field this had been writing one byte short, and where
  the two still disagree — three bytes of the settings block — the code says so rather than picking.
  It also vendors **[mr-ransel/petkit-ble-reverse-engineering](https://github.com/mr-ransel/petkit-ble-reverse-engineering)**,
  which is the W5 protocol itself: framing, the command set, and what every byte of a status means.

The rest was worked out here, against real firmware and real traffic: the event code tables and the
evidence grade on every row, the MQTT authentication, the media encryption and the stitching of a
visit's chunks, the on-device patches, and the handful of device behaviours that only ever show up
in a capture.

## ⚖️ License

[GPL-3.0-or-later](LICENSE). Free to use, study, modify and redistribute, including commercially —
but a modified version you distribute has to stay under the same terms with its source available.

Third-party components keep their own licences: the reference work above (both Jezza34000 projects
and ha-petkit are MIT), the shipped `dropbear-mipsel` binary carries its own notice in
[`addon/petkit_local/web/static/bin/`](addon/petkit_local/web/static/bin/), and the image installs
FFmpeg from Alpine (Debian on 32-bit ARM).
