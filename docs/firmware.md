# Firmware

Two separate things: patching a device so that it can use MQTT here, and asking PetKit
whether it has a newer firmware.

## Patching a T3, T4 or D4

These models trust exactly one certificate for MQTT, compiled into their
firmware, so no broker but PetKit's can serve them. **Maintenance → Patches** has a
card for each one that rebuilds the firmware with that certificate swapped
for one this app holds the key to — PetKit's own image, otherwise byte for
byte — and flashes it over the air, the way the device takes any update.

![The card of a Pura Max 2 that has not been patched yet](../assets/panel-firmware-patch.png)

1. **Fetch from PetKit.** Asks PetKit, signed as the device, for its model's
   current firmware, and keeps both PetKit's image and the patched one. It
   needs the signing secret PetKit knows for this device: one it learned
   through proxy mode, or one imported with `dev_signup`. A device whose
   secret was issued here is refused (`704`). If your DNS points PetKit's
   names at this app, set *DNS for upstream lookups* (Settings → PetKit cloud) first.
2. **Flash patched.** The device is told on its next heartbeat, or takes it
   the next time it boots. Keep it powered until the card's log says done.
3. **Roll back to stock** flashes PetKit's image back the same way. A patched
   device is on MQTT and no longer polls the heartbeat, so arming a job closes
   its MQTT session and the broker refuses it until the job ends, so it falls
   back to the heartbeat and is told there. If the card still says it is
   waiting, power-cycle the device.

A flash writes the device's spare firmware partition and switches to it. The
partition it was running from keeps its old firmware, and the device falls
back to that if the new one ever fails to start, so one flash is enough.

Once it is patched, the device is handed the broker name every patched device
shares — `petkit-local-mqtt.iot-as-mqtt.eu-central-1.aliyuncs.com`, shown on
the firmware card — and it then connects over MQTT instead of polling the HTTP
heartbeat, so a command reaches it in well under a second. For that to work the
name has to resolve to this add-on: add one DNS record pointing it at the HA
host, the same kind of record the HTTP-only mode needs, once for all your
patched devices. The card says whether it already resolves here. The broker
answers to that name with a certificate the patched firmware trusts; no device
option changes, and nothing happens for a device you have not flashed. Rolling
back to stock hands it the placeholder key again and it returns to HTTP.

A device patched with version 2.2.1 or earlier was handed a name of its own,
`<productKey>.iot-as-mqtt.eu-central-1.aliyuncs.com`, and keeps dialling it
until it next asks for its credentials, which it does when it boots. Keep that
record until the card shows it connected under the shared name, then remove it.

It has worked on a T4 and a D4, and has not been tried on a T3. It is done at your
own risk, like every patch.

## Checking for a firmware update

**Devices → a device → Advanced → Check for updates** asks PetKit which firmware it
lists for that device and compares it with the one the device runs. PetKit is asked
once per press, never on a schedule, and nothing is downloaded or installed.

![A device's Advanced tab, with Check for updates](../assets/panel-firmware-check.png)

An official update can remove the patches applied to a device, or stop it from
talking to petkit-local, so petkit-local never installs one by itself.

PetKit answers only a device it knows: one that has never been signed up with PetKit
is refused, and the panel says so. If your DNS points PetKit's names at petkit-local,
set **DNS for upstream lookups** in Settings first.

PetKit's answer depends on how the question describes the device, so petkit-local
repeats the one the device last asked by itself. A YumShare Dual-Hopper 2 asks when it
starts and every 8 hours. Until petkit-local has heard it once, the page says so: press
**Restart** on the device's page and check a minute later. The T3, T4 and D4 can be
checked without it.

### An EverSweet Max (CTW3)

A Bluetooth fountain has no identity of its own at PetKit, so PetKit answers this
question only to a signed-in account. Set yours under **Settings → PetKit cloud →
PetKit account**: email, password and the account's country in two letters. The button
is then on the fountain's Advanced page. Other Bluetooth accessories do not have it.

- The account is used for this one question, when you press the button. Nothing else
  in petkit-local uses it.
- PetKit keeps one session per account. petkit-local signs in at the first check and
  uses that session again for the next ones, but opening it can sign you out of
  PetKit's own app, and signing in there again ends it.
- It is kept in `/data/petkit_account.json`, and so in backups of the add-on. The
  password is there as the MD5 that PetKit's login takes, which is enough to sign in:
  treat that file as you would the password. **Remove account** erases it.
