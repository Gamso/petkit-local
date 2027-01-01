# Changelog

## Unreleased

### Fixed

- **The Wi-Fi signal no longer goes blank** when a device on HTTP sends a report without
  it. The last reading is kept until a new one arrives.

## 2.9.1 — 2026-12-31

### Fixed

- **A camera without MQTT gets a pet's new photos at once** (issue #300). Only a camera on
  MQTT was asked to fetch them, and a YumShare Solo 2 on HTTP still had none of them two
  days later, until it was restarted. It is now asked at its next heartbeat, a few
  seconds later, or when it is back if it was off. The Facial Recognition switch reaches
  it the same way.

## 2.9.0 — 2026-12-31

### Security

- **A device's address must be an address** (issue #267). Anything on the network could
  name one for a camera that was really a line of go2rtc's configuration, and so run a
  command in the container. It is now refused, and what go2rtc is given is always
  written as one string. No setting to change.

### Fixed

- **Wrong passwords sent all at once are slowed down too** (issue #268). The phone app's
  sign-in locks an address out after each wrong password, but attempts sent together were
  all checked before the first one counted. An address now has one checked at a time.
- **Behind a reverse proxy, a stranger's wrong passwords no longer lock you out**
  (issue #295). Unless its address had been entered in the panel, every visitor looked
  like the proxy and shared one lockout. A proxy on your network, Cloudflare and a
  Cloudflare Tunnel are now recognised by themselves. With the address entered, a
  made-up `CF-Connecting-IP` escaped the lockout: it now counts only from Cloudflare.
  **Trusted reverse proxies** is only needed for a proxy outside your network.

### Changed

- **A traffic capture stops by itself** (issue #293), after 24 hours or at 500 MB,
  whichever comes first. Left on, it filled the disk. Both limits can be changed or
  turned off next to the switch, under Maintenance → Live traffic. A capture that is
  already on when you update gets them too. No file is deleted.
- **Something on the network can no longer fill the server up** (issue #269). An upload
  is refused once the disk is nearly full (512 MB left, or 5 % of a small disk), at most
  64 devices can register themselves, and an MQTT message of more than 1 MB closes its
  connection. A refusal is in the log, and says what to do.
- **Check for updates says what it waits for** (issue #265). A model with a camera has to
  look for an update by itself once before PetKit can be asked about it. Its page now
  says so before you press, and that a restart is enough, instead of answering with an
  error.
- **The panel refuses a name it does not know** (issue #279). A web site could make its
  own name point at the panel and use it through your browser. An IP address, names like
  `nas` or `nas.local`, Home Assistant's sidebar and the host of `api_url` work as before.
  **If you open port 8099 under a public name of your own, add it to `panel_hosts`**
  (`--panel-hosts` outside Home Assistant).
- **Uploads still waiting to be sorted are no longer readable** (issue #281) through the
  panel or the phone app. Anyone on the network can send one, and a web page among them
  would have run as the panel.
- **Proxy mode's filter reads PetKit's answers as the device does** (issue #283). A
  command written with other capitals, or followed by stray text, went through.
- **The documentation has a page per subject** (issue #297), in the repository's `docs/`
  folder, with pictures of the panel. The Documentation tab keeps the options and the
  ports, and links to the rest.

## 2.8.0 — 2026-12-30

### New

- **petkit-local can read an EverSweet Max (CTW3) with the server's own Bluetooth**
  (issue #254): its drinks, status and firmware arrive every 30 minutes with no
  phone near it. Off by default: **Settings**, **Server Bluetooth** on the fountain's
  page. Turning it on fetches the pairing secret from PetKit if none is held. The
  phone app then asks petkit-local to sync instead of connecting to the fountain. A
  container needs the host's D-Bus socket: DOCS.md, "The server's own Bluetooth". Not
  available in the Home Assistant app yet. The connection and the status are confirmed
  on a real fountain; a drink read this way is not yet.
- **A Bluetooth fountain's warnings are in the Timeline** (issue #256), like every
  other device's errors: water low, breakdown, filter to replace, low battery, when
  each starts and when it is over. The time is that of the reading that saw it. Its
  cards also name the fountain now.
- **The panel has a search box** (issue #236), on every page: `Ctrl K` or `/`,
  or the magnifier. It finds a setting, an action or a page by its name, by its
  device ("feeder volume") or by an everyday word, French included ("son",
  "lumière"), and shows the value set now. A result opens the page and outlines
  the control; it never runs the action itself.
- **A YumShare Dual-Hopper 2 restarts its camera program by itself** (issue
  #220) before it runs out of memory. That program keeps 8 MB of address
  space per connection and serves no video after some 370 of them, until the
  feeder restarts. Local Camera Streaming now adds a loop to the feeder's
  startup script: every five minutes it looks at the program's memory, and
  replaces it past 2.5 GB. **Press Apply again in that patch's details to get it.** Not
  yet confirmed on a real feeder.
- **The firmware of an EverSweet Max (CTW3) is shown** (issue #232), in the app and on
  the fountain's Advanced page. Only the phone can read it, over Bluetooth: it
  arrives the next time an app that knows how syncs the fountain's drinks.
- **The panel is easier to find your way in** (issue #222). It has five
  sections instead of eight tabs, at the bottom of the screen on a phone:
  Patchers, Log and Capture are now under **Maintenance**, and Provision is
  **Add a device**, in the list of devices. Devices shows one device at a time.
  Its first page says what needs attention (a hopper empty, a camera with no
  video), then its readings, the actions of every day and what happened today;
  settings, schedule, camera and technical details have a page each. A reload
  stays on the same page and the browser's Back button works.
- **The Timeline shows a day at a glance** (issue #224). The day in numbers at
  the top, then one line per event with a small picture, by part of the day.
  Animals that came by several times in a row share one line, to unfold. The
  video and the details open beside the list, or over it on a phone, with a
  button to download it and one to add the picture to a pet's face photos.
- **The Timeline's day is drawn over 24 hours** (issue #234): a line per pet,
  one for the animals nobody recognised and one per device, with a mark where
  they ate, drank, used the litter box or were served. A mark opens its event.
  Animals that only walked past a camera, most of a busy day, share one
  line at the end of the list; the "Pet" filter still lists them.
- **A meal that put out nothing is no longer called completed** (issue #244). A YumShare
  Dual-Hopper 2 can end one normally with no food in the bowl. It is now a
  failed meal, in the panel, in the app and in the app's notifications.
- **A Dual-Hopper's meal says how many portions it put out**, per hopper, in the
  Timeline. One that stopped short reads "Feeding incomplete (result 9)", not
  "Feeding result 9".
- **The Pets page starts with the pets** (issue #226): each one's weight and how
  it changed over 30 days, what it did today, and its face photos with one line
  saying whether the devices accepted them. Recognition settings, adding a pet
  and the import from PetKit are below.
- **A fault says what it means and what to try** (issue #237), on the device's
  first page and in the Timeline: on a Pura Max, "The waste bin is not in place.
  Push the waste bin all the way in." where the panel said "hallB". A fault
  nobody has identified keeps the device's own name for it.
- **Maintenance is shorter to read** (issue #228). A patch is one line, saying what
  it is for and whether it is active, with its details to unfold. Live traffic
  shows one line per thing that happened instead of one per request, with filters
  for problems, commands and media, and can be paused. Recording it to files is
  on the same page, no longer in Settings.
- **The panel says when something last happened** (issue #238) where it only had a
  count for today: "Last visit 4 days ago" instead of "Times Used 0" on a
  litter box and in the list, when a pet last ate and last used a box on its
  card, and on an empty day of the Timeline a button to the last day that has
  something.
- **Three outcomes are said in words instead of a number** (issues #248, #252): a
  Dual-Hopper's meal cut short names the hopper that ran empty, and the short
  deodorizing a litter box runs as it starts cleaning up after a visit is
  "completed (short)", not "result 6". Leaving maintenance reads as completed
  too, not "result 5".
- **Settings come one section at a time** (issue #230): PetKit cloud, Phone app
  access, Recordings, Import configuration and Server. What only matters in
  proxy mode is folded until it is on.
- **A device's settings are sorted by subject** (issue #239): meals, cleaning,
  water, sounds, camera, what it detects and records, buttons and lights. A line
  under a name says what it does where the name is not enough, and a setting
  that only matters with another sits under it.
- **Surplus Level says from how full a bowl a meal is skipped** (issue #250),
  now that a Dual-Hopper has confirmed it: 30, 60 or 80, on the scale of Bowl
  Surplus.
- **Add a device works on a panel without HTTPS** (issue #230). It now starts with
  a choice: this browser, or one command to run on any computer with Bluetooth
  near the device. The page writes the command and has the script to download.
- **A button says whether PetKit has a newer firmware for a device** (issue #259):
  **Check for updates**, on the device's Advanced page, with the version it runs, the one PetKit
  lists and when that was asked. PetKit is asked only when you press it, and nothing
  is installed. A model with a camera can be checked once it has looked for an update
  by itself, which a YumShare Dual-Hopper 2 does every 8 hours: PetKit has to be asked
  in its words. Not confirmed on a real device yet.
- **The same button on an EverSweet Max (CTW3)** (issue #261), in your PetKit account: PetKit answers
  this question about a Bluetooth fountain to nobody else. Set the account under
  **Settings**, **PetKit cloud**. It is used when you press the button and never
  otherwise, but a check can sign you out of PetKit's own app. Not tried with a real
  account yet.

### Fixed

- **A litter box no longer forgets its last visit and cleaning at a restart**
  (issue #246): Last Visit, Last Cleaned, Last Pet and Pet Weight said nothing
  until the next one, which can be days away for a cat that goes outside. The
  same goes for the last deep clean of an EverSweet Ultra.

## 2.7.0 — 2026-12-29

### New

- **Every command-line flag can be set by an environment variable** (issue
  #203, from upstream alex-so-3/petkit-local#75), for a run outside the Home
  Assistant app: `PETKIT_` and the flag's name, as in `PETKIT_API_URL` or
  `PETKIT_NO_HA=true`. A flag wins over its variable, and an empty variable
  counts as unset. The container's command must still be
  `python3 -m petkit_local.main`. Nothing changes for the Home Assistant app,
  which reads none of them.
- **Watch a camera live from the panel** (issue #207, from upstream
  alex-so-3/petkit-local#76). A **Watch live** button on a camera's page plays
  it with sound, through the panel's own address, so there is no port to map
  and it works behind a reverse proxy too. It needs Local Camera Streaming, as
  every live view does. The camera is let go when the window is closed or the
  tab is hidden.
- **Set a device up over Bluetooth without a browser** (issue #209, from
  upstream alex-so-3/petkit-local#46). `ble_provision.py` does what the Provision
  tab does from a command line, for a panel on plain HTTP or a server with no
  screen. The file can be copied alone to the computer that has Bluetooth; see
  "Without a browser" in the documentation.
- **Edit a paired Bluetooth accessory** (issue #217). Its page in the panel
  has an **Edit** section to change the device that relays it, its Bluetooth
  address, its secret, its label, its poll interval or its scan type. Until now
  that meant filling in the pairing form again with the same identifier.

### Fixed

- **A YumShare Dual-Hopper 2's live view no longer dies after three or four
  days** (issue #201). Its camera server keeps 8 MB of address space for every connection it
  is ever given, and after about 370 of them it answers with no video until the
  feeder restarts. petkit-local was using them up by itself, checking the
  camera every ten minutes. It now checks when it starts, when the feeder
  restarts or changes address, and when the live view fails. Measured on a D4SH
  (fw 916). Each live view still costs one connection. Meal videos were never
  affected.
- **"Raw parsed state JSON" on a Bluetooth accessory's page stays open.** It
  closed again as soon as it was opened.

### Changed

- **Food Replenished now serves one portion from an empty hopper** (issue
  #215), on a feeder that reports each hopper (YumShare Dual-Hopper 2). Until
  now it did nothing there: refilled and acknowledged, the feeder went on
  beeping until its next full feed, because it only believes in food it has
  just served. Each hopper reported empty gives one portion, whatever portions
  are set for a manual feed; a hopper that is not empty gives none, and a second
  press within a minute serves nothing more. **An automation that presses this
  button can now make food fall.** Every other feeder behaves as before.
- **A Bluetooth fountain is read every half hour instead of every four
  minutes** (issue #213), so its drinks and its state can show up to half an
  hour late. **Read now** in the panel still reads it at once. PetKit's list
  gives each accessory an `interval` of 240, which petkit-local took as its own
  pace in seconds: some 280 Bluetooth sessions a day for the litter box or
  feeder relaying it, where PetKit's cloud asked for 7 in 8 days and a T4 opens
  one by itself about every 4 hours. The device is still sent 240. The pace is
  **Poll interval**, under **Edit** on the accessory's page; one you had
  already changed is kept.
- **go2rtc, the camera relay in the image, goes from 1.9.14 to 1.11.0** (issue
  #205, from upstream alex-so-3/petkit-local#74), with two changes of its own
  followed here. It now gives up on a camera silent for 5 seconds, less than a
  YumShare Dual-Hopper 2 takes to come back, so it is kept waiting meanwhile.
  And it wraps a microphone's sound by default, so talking to a pet over WebRTC
  asks for the plain sound the feeder's command reads. A Dual-Hopper 2 that
  answers with no video behind it is now tried again before the live view
  gives up.

## 2.6.0 — 2026-12-23

### New

- **The phone app can follow a litter box's cycle, and knows when it is in
  maintenance** (issue #197). A device now carries `cycle` in the app API: what
  the box is doing, whether it is running, paused (and why, when that is known)
  or going back into place, when the server was told it started, and how long
  this box's last completed cycle of that kind took, its pauses left out.
  `last_cycle` says how the previous one ended. Both are on `/devices` and sent
  on `/ws` at each start, pause, resume and end. The start survives a restart
  of the server. The end comes from the box: a cycle that goes silent for 20
  minutes, or that a box now idle never closed, ends as `unknown`, and
  maintenance is never ended for being silent. There is no percentage, since
  the box reports none, and no usual length until one cycle has been seen from
  start to end. Checked against what a Pura Max 2 (fw 1.652) sent over MQTT.
  A box that reports none of this answers null. Home Assistant is unchanged.
- **A camera learns of a pet change at once** (issue #174). After a photo is
  added or removed, a pet with photos is deleted or moved to other devices,
  or **Facial Recognition** is switched, each camera concerned that is on MQTT
  is sent `thing.service.discern {"discern_get": 1}`, PetKit's own nudge, and
  fetches its faces again (`dev_discern_pic`). Until now it did so only at
  boot and about hourly, which is why a new photo showed **Waiting for** for
  up to an hour. Verified on a D4SH (fw 916): the request followed 13-14 ms
  after each nudge. A burst of changes, such as a cloud import, sends one
  nudge per device. A device on HTTP still waits for its own request.
- **Home Assistant's Feeding Schedule shows the real plan, however many
  meals** (issue #188, from upstream alex-so-3/petkit-local#69). HA drops a
  text state over 255 characters, and the plan as JSON passed that at about
  four meals: HA kept showing an old plan, and saving it back overwrote the
  real one. A plan that repeats every day is now shown and typed as
  `07:00=10, 18:30=10` (single hopper, the amount in the device's own unit, as
  the panel's editor shows it) or `07:00=1+0, 18:30=0+1` (Dual-Hopper, one
  amount per hopper). A bare time is one meal of the default size, `none`
  clears the meals, and the one-off feeds are kept. A plan with weekday groups
  stays JSON, which is still accepted on save. An empty or malformed save is
  refused instead of stored. The entity is now named **Feeding Schedule**, and
  its entity id is unchanged. A schedule saved in the panel now reaches HA at
  once, not at the device's next state report.

### Fixed

- **A Fresh Element Solo (D4) is no longer sent more meals than it can take**
  (issue #187, from upstream alex-so-3/petkit-local#68). PetKit sends a D4
  (fw 1.267) only the five soonest of today's and tomorrow's feeds, and one
  served seven or eight reboot-looped every ~2 minutes until its schedule was
  cleared. `dev_feed_get` and the schedule push now stop at five for a D4,
  soonest first; the schedule itself is unchanged, and so is every other
  model. Its signup settings also carry `feedSound` (off), as PetKit's do: a
  block without it and `lightRange` reboot-looped that D4 too. The rest of
  that pull request was already here: a single-hopper meal is sent as one
  `a`, and `factor` is in the D4's settings. Not tested on a D4 here.
- **A full waste bin is no longer announced as a fault.** A Pura Max 2 (fw
  1.652) that finishes emptying into a full bin sends `error_start
  {"err": "full"}`, and the phone app rang with "reports a fault". It is now
  only the **Waste bin full** alert, a consumable, which follows once the bin
  has read full for a minute. It also left `full` in Home Assistant's
  **Error** sensor beside **Waste Bin Full**; that sensor now keeps to real
  faults.
- **A fault alert carries the fault's name to the phone.** The push message
  and the notification socket have a new `faults` key: the device's own flag
  names (`blk_d`, `hallT`), so the app can say what failed in the phone's
  language. The fault's text still never leaves the server.
- **A feeder's day of totals starts at 0 even when nothing was dispensed**
  (issue #191). Times Dispensed, Total Dispensed and the per-hopper amounts
  began a new day only when a meal put food out. A day whose every meal was
  held back by surplus control, or by a paused plan or a jam, went on showing
  the previous day's figures. They now restart at the device's own midnight
  (the time zone it is served), in Home Assistant and in the app alike. A
  device whose clock is already past that midnight is not rolled back.
- **An error now says which fault it was** (issue #193). A D4SH's
  `error_start` carrying `{"err": "blk_d"}` read just **Error** in the panel,
  the app and its notifications, though the fault is named in the feeder's
  own error table. It now reads **Error - dispensing blocked**, and its end
  **Error cleared - dispensing blocked**. The same goes for every flag of a
  feeder's or a W7H's error table. A flag that table does not name stays out
  of the label, as before. Past events are relabelled too, since labels are
  worked out when they are read.

## 2.5.0 — 2026-12-13

### New

- **The phone app can set a device's time zone and its facial recognition**
  (issue #169), until now panel-only. The time zone is
  `GET`/`PUT /app/v1/devices/{id}/timezone`: automatic or a fixed offset, pushed
  to the device as the panel's override is. Facial recognition is a new
  **Facial Recognition** switch, shown in Home Assistant and in the app on every
  device that does recognition; it is the panel's AI toggle, stored in the same
  place.
- **An EverSweet Max 2 (CTW3) shows its light and do-not-disturb schedules**
  (issue #148). Each time its parent opens the Bluetooth link, the fountain is
  also asked for both schedules (cmd 215 and 216, as PetKit's app asks), which
  it answers through a parent's relay. Three new read-only entities: **Light
  Schedule** (whether the light follows its schedule), **Light Hours** and
  **Do Not Disturb Hours** (`22:00-06:00`). The battery read the issue also
  named is not added: the status block already carries the battery voltage and
  percentage.
- **A camera-generation device can be restarted from the panel, Home Assistant
  and the app** (issue #180). A new **Restart** button on every embedded-Linux
  model (T5, T6, T7, D4H, D4SH, W7H) sends `reboot` through the firmware's own
  shell command, over MQTT or on the next heartbeat. It is confirmed before it
  is sent: the device goes off line for about a minute. It is for a process
  that stops while the device stays on line, as a D4SH's live video did after
  4.7 days of uptime.

### Fixed

- **A feeder's meal result is no longer read in a litter box's words** (issue
  #166). In a feed's event detail, `result` was rendered through the cleaning
  cycle's table (a D4SH meal read "terminated") and `err_code` through the
  feed-result table, which names `result`. Both now use what is known of a
  feed: `result` through the feed results, `err_code` as its raw number.
- **A meal that dispensed food is no longer called skipped.** `result: 10`
  ("skipped (bowl not empty)") arrived from a D4SH beside two portions from
  one hopper and one from the other; such a meal now shows `result 10`, graded
  conflicted, and a skip still reads as one when nothing came out.
- **Patchers no longer time out on a Dual-Hopper 2 whose httpd never starts**
  (issue #172, upstream alex-so-3/petkit-local#56). A patcher reads files and
  command output off the device through a temporary `busybox httpd`, started
  in busybox's daemon mode. On a D4SH's BusyBox v1.35.0 that mode spins
  without ever binding its port, so every run failed after 60 s with "could
  not determine writable patch storage". The httpd is now started in the
  foreground and put in the background by the shell, which binds on every
  build.
- **Food Replenished now says what it does** (issue #167). On a D4SH, five
  presses left an empty hopper's `food2: 0` in place; what cleared it was a
  feed from that hopper dispensing its full portion. The button stays on every
  feeder that had it, with a description saying it only acknowledges the
  food-low alert: a `?` beside it in the panel, and a new `description` field
  on every action of the app API (null for most).

### Project

- **cryptography 51.0.1 and SQLAlchemy 2.1.10** are now the minimum, and the
  image is locked to them. cryptography 51's breaking changes (DSA, Fernet,
  `*_into` methods) touch nothing the add-on uses.

## 2.4.0 — 2026-11-29

### Before you update

- **Phone notifications no longer go through an ntfy server.** The phone app
  receives them over its own connection to the app API, or at the UnifiedPush
  endpoint it registers when it signs in; neither needs anything set up in the
  panel. The **Phone notifications** card and its server, access token and
  topic are gone, and nothing in the add-on contacts an ntfy server any more.
  If you subscribed the ntfy app to that topic, it stops receiving; use the
  phone app instead. (The ntfy app still works as the phone's UnifiedPush
  distributor: that is the app's choice, not a panel setting.)
- **The kind switches moved to Setup → Phone app access**, under the signed-in
  phones. They apply, as before, to every phone and every way it receives
  notifications. They are kept in `/data/notify_kinds.json`: at the first
  start an existing `/data/ntfy.json` gives up its switches to it and is
  deleted, with the access token it held.

### New

- **In proxy mode, a camera can recognise this app's pets instead of PetKit's**
  (issue #130). Until now proxy mode always handed a camera PetKit's answer to
  `dev_discern_pic`, the pets and photos of PetKit's app, so the pets managed
  in the panel took effect only with proxy mode off. **Setup → Settings** now
  has **Pets for recognition**, shown while proxy mode is on: **PetKit** (the
  default, as before) or **petkit-local**, which answers that request with the
  Pets tab's pets and does not forward it to PetKit. `dev_discern_config`, the
  detection thresholds, is relayed as before. The camera replaces the faces it
  extracted from the old set (`/system/feature.bin`) at its next request, at
  boot or within about an hour. A pet brought across with *Import from PetKit*
  answers to PetKit's id and ours alike, so visits keep their pet across the
  switch. The setting is kept with the other proxy settings in
  `/data/settings_overrides.json` (`proxy_pets_source`: `petkit` or `local`),
  and the app API reads and changes it at `GET`/`PATCH
  /app/v1/settings/pets-source`.
- **A Pura Max 2 with a linked Pura Air switches the K3's light** (issue
  #133). A new **K3 Light** switch (`k3_light`) on the T4, not on the K3,
  which is Bluetooth-only and driven through its litter box: on sends
  `thing.service.start {"start_action":7}`, off `thing.service.end
  {"end_action":7}`, over MQTT when the box holds a session and through its
  heartbeat otherwise, like its other commands. That is what PetKit's cloud
  sent for the owner's toggles in a proxy capture of 2026-11-21 (T4 1.652);
  for on, the box answered `work_start` with action 7 and its
  `device.k3LightSwitch` went 0 -> 1, which is now read (from either
  transport) as the switch's state. For off, the box's answer was not
  captured, so it is graded `inferred` in `events/codes.py`. Whether the K3
  turns its light off by itself after `singleLightTime` is not known; the
  switch follows what the box reports. It is offered only while the box
  holds a K3: the `k3Id` it reports, or before its first report since a
  start, the K3 linked in the panel. Home Assistant gets it, or loses it, as
  soon as that changes. The phone app gets it like any other switch: in the
  device's `entities`, and `PUT /app/v1/devices/{id}/entities/k3_light
  {"value": true}`.
- **A Bluetooth accessory is named by its generation too: a CTW3 can be an
  EverSweet Max 2** (issue #115). PetKit sells the EverSweet Max Cordless and
  the EverSweet Max 2 under the one codename `ctw3`, so every one showed as a
  Cordless. An accessory's panel now has the same Model card as a WiFi
  device: Automatic, or each generation. The choice is kept in
  `ble_devices.json` and renames the accessory in the panel, as Home
  Assistant's device model (re-announced at once; entity ids and the HA
  device name are unchanged) and in the app API, whose accessory
  `model_name` and `generation` are no longer always the codename's name and
  null. It is never learned: PetKit's relay list gives every CTW3 the same
  `type: 24`, and nothing the fountain sends is known to tell the two apart,
  so the owner's choice is the only way in. The panel's
  `/api/ble/{id}/model` takes `{"generation": 2}` or `null`, like a device's.
- **An unplugged CTW3 shows that it is on battery** (issue #116). It reports
  mode 3 then, which was thrown away as "the smart cycle's sleep half", so the
  fountain went on showing the mode it had on mains. PetKit's app 13.8.1 reads
  3 as the battery mode it cannot select, and no capture shows a smart cycle
  reporting it (graded `inferred` in `events/codes.py`). Now the **Flow Mode**
  select shows *battery* in the panel and the phone app and goes unknown in
  Home Assistant, which cannot show a value it does not offer, and a new
  read-only **Battery Mode** binary sensor (`ctw3_battery_mode`) turns on.
  Normal and Smart are refused while it lasts, as PetKit's app refuses them:
  nothing is sent, and the app API answers 422 `on_battery`. Pause
  (`ctw3_working`) still works on battery, restating mode 3 as PetKit's own
  Pause does. The panel's select no longer falls back to its first option for
  a value it does not offer.
- **A CTW3 is asked for its drink history, and its drinks reach the
  timeline** — under the fountain's own id, not the litter box or feeder that
  relays it. Until now only its status and settings ever arrived, so a CTW3
  had no history at all. Once a fountain has answered its link-up reads, it is
  sent the request PetKit's app sends (cmd 212, empty), at most once per relay
  session and once every 15 minutes, and never with no event store. Each
  record (a 4-byte time and a 2-byte stay in seconds, big-endian) becomes one
  **drinking** card timed by that stay, in the panel's and the phone app's
  timeline, its Drinking chip, and `/app/v1/timeline?device=<fountain id>`. A
  record sent twice is one drink, and the newest stored is kept in
  `ble_devices.json` (`history.cursor`) so a restart does not re-read. All of
  it comes from PetKit's app 13.8.1 and none of it has been seen from a real
  fountain yet (graded `inferred` in `events/codes.py`, with the bytecode it
  came from). Only the request is sent: PetKit's app goes on to start a stream
  whose setting is the phone's Bluetooth MTU and to acknowledge every batch,
  and none of that can be known from this side of a relay. If the fountain
  answers that records are waiting and none arrive, the log says so when the
  session ends; a capture of that session (Setup → Settings) is what would
  finish it.
- **The phone app can create, edit and delete pets, and add their face
  photos** (issue #131). Until now the app API could only read pets. New
  routes: `POST /app/v1/pets`, `PATCH` and `DELETE /app/v1/pets/{id}`, and
  `/app/v1/pets/{id}/faces` to list and add reference photos (the body is the
  JPEG itself, at most 16 MiB, cropped and scaled to 224x224 as in the panel)
  with `DELETE` and `/photo` on each face. The rules are the panel's, moved
  into `PetRegistry` so both use them: a changed weight forgets the learned
  one, a pet holds at most 6 photos, a face is only ever reached through the
  pet that owns it, and a new or edited pet is announced to Home Assistant.
  The app sends weights in grams and is refused (400 `invalid_pet`, 415
  `not_jpeg`, 409 `too_many_faces`, 413 `photo_too_large`) where the panel
  would quietly drop a bad value. Each pet now lists its `faces`, every
  device says whether it recognises pets (`supports_ai`), and `/app/v1/ws`
  sends a `pet` message when one is created or changed — from the app at
  once, from the panel within 30 s — and `pet_removed` when one is deleted.
- **Face photos are checked on upload, and each one says which devices took
  it** (issue #132). A photo under 224 px on its short side is refused (panel:
  400; app API: 422 `photo_too_small`), since it would have to be enlarged to
  what the recogniser is fed. Anything else is accepted with warnings, in the
  upload's new `quality: {checked, warnings}`: `blurry`, `too_dark`,
  `overexposed` and `not_square`. They are judged on the photo as uploaded,
  on the same 224x224 centre crop the device gets, decoded by ffmpeg; without
  ffmpeg those three are not checked (`checked: false`) and the upload goes
  ahead. The blur threshold is provisional, set on synthetic images rather
  than real reference photos. Each face now lists `accepted_by` (the pet's
  devices whose state report holds it in `discernPic`) and `waiting_for`
  (those that recognise pets and do not yet), in the app API and in the
  Pets tab, which shows them as badges under each mugshot, keeps an upload's
  warnings on its tile, and says what makes a good one: one pet, head facing
  the camera, close-up, good light.
- **The phone app can sync an EverSweet Max 2's (CTW3) drink history over
  its own Bluetooth** (issue #141). The fountain hands its history only to a
  phone connected to it directly: through the litter box or feeder relaying
  it, it answers reads and nothing else (#140), which is why no drink ever
  reached the timeline. Two new app API routes serve that sync.
  `GET /app/v1/accessories/{id}/ble-sync` gives the app the fountain's
  Bluetooth address, its pairing secret (8 bytes of hex, as the fountain's
  security check takes it) and the time of the newest drink already held; it
  answers 409 `secret_unknown` while no secret is held, and the fix is
  **Import from PetKit** in the panel, on the device the fountain is paired
  to. Nothing asks PetKit for it otherwise. The secret is a credential: only
  a signed-in phone gets it, the answer is marked `no-store`, and it is never
  logged. `POST /app/v1/accessories/{id}/drinks` takes the records the phone
  read, up to 5000 per upload, and stores each one exactly as a relayed
  record is stored, through the same code: a drink that ever arrives both
  ways is one card, and implausible records are counted in `skipped` rather
  than refused. A drink card on a fountain now also reaches `/app/v1/ws` as a
  `timeline` message, which it never did for an accessory.

### Fixed

- **A patched ESP32 (Pura Max 2) that reconnects should keep receiving over
  MQTT** (issue #150; to be confirmed on hardware). After a reconnect that took
  over its still-open connection, the T4 stopped receiving anything we sent:
  each `data_get` timed out after 3 s, it fell back to the HTTP heartbeat for
  about an hour, and commands sent meanwhile, such as switching the K3's light
  off, waited. Its own messages kept arriving. The broker delivers correctly in
  every case we could test, so the fix rests on a hypothesis: the T4 reconnects
  asking to resume its session, the broker answered "session present", and the
  firmware then seems not to set up its subscriptions again. Every device
  connection now starts a fresh session and is told no session exists. Nothing
  is lost: the add-on already subscribes the device itself on every connect,
  and everything it sends a device is QoS 0.
- **A Dual-Hopper 2 in proxy mode no longer restarts its camera every 82 s**
  (issue #129). Its live view froze after 5–20 s, and recognition and recording
  ran only about 20 s out of every 82. With proxy mode on, the device is handed
  PetKit's own `dev_discern_pic` answer, and one of the account's reference
  photos there was a raw 4096×3072 JPEG instead of the usual 224×224 face crop:
  the camera process (`media`, fw 916, 92 MB of RAM) fetched it on every start
  and died in OpenCV (`Insufficient memory`, 37 748 736 bytes). Now every photo
  URL in that answer points at the add-on's own `/faces/` route
  (`/faces/cloud_<face id>.jpg`), which serves the cloud's photo normalised to
  224×224, as a photo uploaded in the panel is. Ids, colours and the order of
  the list are the cloud's. The photo is fetched only when the device asks —
  while its `dev_discern_pic` reply waits (3 s at most, for all of them), or
  when it downloads the URL — never on a timer, and kept in
  `/data/faces_cloud/`, so a restart does not break a URL the device already
  holds. A photo that cannot be fetched or normalised is dropped from the
  answer, never passed on raw. Each rewrite and drop shows in the panel as a
  `face photo` redaction. A device that already holds the big photo in
  `/tmp/pet_face_pic.jpg` keeps it until it reboots (`wget -c` will not replace
  it), so reboot it once after updating. Not yet confirmed on the device
  itself.
- **A CTW3's drink history now gets the time to arrive** (issue #126). Right
  after the history request (212) the fountain pushes its status by itself,
  and that status reply cleared every read the relay was waiting on, the 212
  included: the relay hung up 0.3 s after asking, so no drink ever came back.
  A status reply now settles the status and settings reads only, and the
  session stays open until the 212 is answered.

- **A Dual-Hopper 2's live view no longer freezes after 5–20 seconds**
  (issue #128). Its camera pipeline restarts about every 82 s, viewers or not,
  and tserver never re-attaches an open connection afterwards: the stream
  stopped dead (measured 2026-11-21: ~27 fps for 19 s, then nothing for over
  a minute, with nothing waiting on the camera's side) while a new connection
  worked. When the camera sends nothing for 3 s while go2rtc is still
  reading, the relay (`media/tserver_relay.py`) now resets that connection,
  opens a new one with the usual retries, and splices it onto the stream
  go2rtc already has: the new FLV file header is dropped and every tag's
  timestamp shifted to carry on 40 ms after the last one sent, so go2rtc
  sees a short gap rather than a dead camera. The first connection still
  passes through byte for byte. A reopen that fails, a stream the relay
  cannot follow tag by tag, or a fourth stop within a minute ends the stream
  as before. Not yet confirmed on the device: how go2rtc and the browser take
  the seam, and that the codec parameters do not change across a restart
  (go2rtc keeps the ones it read first).
- **A Dual-Hopper 2's live view no longer dies after the first viewer**
  (issue #122). Its camera (the camera patcher's tserver, fw 916) serves one
  client at a time and never closes its side when a client hangs up normally:
  every later connection then waited 15–20 minutes, so live view worked after a
  boot and stopped at the first availability probe or the first viewer leaving.
  A connection closed with a TCP reset frees it (measured 2026-11-21). For that
  model only (`d4sh`, `patchers/camera.py::RELAYED_MODELS`), go2rtc now reads
  the stream from a relay inside the add-on, on `127.0.0.1:1985`
  (`media/tserver_relay.py`), instead of from the device: the relay holds the
  device's one connection, passes its FLV through byte for byte, resets it
  when go2rtc lets go or the add-on stops, retries a camera that gives no
  response within 8 s (resetting each attempt, three in all), and refuses a
  second connection to the same camera with 503. The availability probe on it
  resets too, retries a silent camera the same way, and is skipped while a
  viewer holds the connection rather than racing it. The
  stream stays `main.flv`. Every other model is read exactly as before. Not yet
  confirmed on the device itself: that go2rtc's own reconnects through the
  relay keep the camera usable over days.
- **A CTW3's battery working and sleep times take PetKit's ranges**: 15–300 s
  and 60–10800 s, in steps of 15 and 60, as PetKit's battery-mode window
  offers them. They were 15–3600 and 60–7200. An accessory's number write —
  from Home Assistant, the panel or the phone app — is now refused outside its
  bounds rather than sent; past 65535 it used to fail mid-request. The CTW3's
  smart-mode times are named **Intermittent Run Time** and **Intermittent
  Rest Time**, PetKit's word for the mode (entity keys unchanged).
- **A litter box relaying a Bluetooth fountain no longer fills the Timeline
  with relay plumbing.** A T4 on HTTP relaying a CTW3 reports each relay
  session as `dev_event_report` codes 51 (relay started), 52 (relay finished)
  and 53 (relay data) — the HTTP twins of the `ble_relay_*` MQTT topics, which
  were never stored — and every one of them became a Timeline card: 30 in a
  week on one box, plus three `connect_start` over MQTT, both shown as
  "Event 52" / "Event connect_start". One rule now covers both transports: a
  report of the `system` kind is handled for what it carries (its state block
  still updates the device) and never stored, so it reaches neither the
  Timeline (panel or phone app, cards and chip counts) nor a notification.
  The rows already stored are hidden rather than deleted, since they hold the
  relayed frames; they stay in the database and its export. Code 52 and
  `connect_start` are new in `events/codes.py`, both graded `inferred`: no
  payload of either is captured, and their meaning comes from the order and
  counts they arrive in (52) and from the name (`connect_start`). Codes 51 and
  53 now list the T4 among the models that send them.
- **A relayed accessory frame whose `cmd` is not a number no longer raises.**
  A list there reached a set lookup in `mqtt/ble_relay.py` and took the
  whole `ble_response` down with it; it is now skipped like any other frame
  nothing can read.

## 2.3.0 — 2026-11-14

The first release published from this fork's own image, `ghcr.io/gamso/petkit-local`.

### Before you update

- **The add-on now comes from this repository.** `config.yaml` points at
  `ghcr.io/gamso/petkit-local`, and the add-on store entry is this repository.
  An install added from another repository keeps pulling that repository's
  image: remove it from the store and add this one. With both added, the store
  shows the add-on twice under the same slug; the slug is unchanged, so data
  carries over.
- **Python 3.14.** The image moves from Python 3.12 to 3.14 on every
  architecture, and `pyproject.toml` now requires `>=3.14`: a source install on
  an older Python is refused by pip. aiohttp's floor rises to 3.14.
- **The first start after updating takes longer on a large history.** The
  events table gains two indexes and the start-up backfill runs one full, paged
  pass before stamping itself done; later starts skip it.
- **A device whose clock disagrees with its locale is corrected about five
  minutes after start**, once (see the timezone entry below).
- **Scripts that post to the panel's API must send
  `Content-Type: application/json`.** A JSON body without it is now refused
  with 415. The panel itself already sends it everywhere.

### Security

- **The device-facing MQTT broker no longer treats any unknown client as its
  own bridge.** Any client id not shaped like a PetKit device was let in on
  every listener, even with `mqtt_strict_auth` on, and could read every frame
  and publish commands to devices. The internal bridge now authenticates with a
  per-process secret; with strict auth on, everything else must be a device.
  With strict auth off the broker stays permissive, as documented, but logs
  such a client as a warning. Signatures are compared in constant time.
- **The panel refuses writes a foreign web page makes the browser send.** A
  state-changing request or WebSocket upgrade marked cross-site by the browser
  is answered 403, and JSON bodies must carry their content type. A page you
  visit can no longer turn proxy mode on or send a device command through a
  reachable panel.
- **Device-supplied markup can no longer run in the panel.** A feeder's
  reported schedule could carry a "deferred feed" whose amounts were rendered
  unescaped. They are escaped now, and a device-reported `feed` is reduced to a
  validated `schedule`.
- **Proxy mode fails closed.** An upstream reply that cannot be parsed for
  redaction is never relayed: the device gets the local answer over HTTP, and a
  non-JSON MQTT frame is dropped. The upstream's TLS certificate is now
  verified when a request is forwarded; only an `https://` upstream written as
  an IP address stays unverified, with a warning.
- **A patcher refuses to run while the device's address is in dispute.** The
  address a patcher downloads from came from an unauthenticated report. Two
  different addresses claimed for the same device within ten minutes, or none
  recently confirmed, now stop the run until the operator names the address.
- **A gzip state report is inflated to 1 MiB at most**, so a small upload can
  no longer stall or exhaust the add-on.
- **Secret query values are masked in the process and panel logs** (naigai).
  The live log still shows request headers.

### New

- **Live view and two-way talk in the browser for the camera models**
  (shinn-y, upstream PR #24; dernassesmart). WebRTC out of the bundled go2rtc,
  a push-to-talk button, and talk-sink fixes for the Axera feeders. Everything
  is closed by default: port 8555 is not mapped, and go2rtc's API (1984) is
  published only with the port mapped **and** `go2rtc_api_password` set, then
  limited to listing and playing streams. New options:
  `go2rtc_api_password`, `go2rtc_webrtc_candidates`.
- **Custom feeding sounds reach a feeder and play** (dernassesmart). Uploads
  are transcoded to the AAC format the firmware plays and served over plain
  HTTP, which the feeder's downloader needs. A device is offered five sounds
  at most; uploads are capped at 2 MB.
- **Per-pet Weight sensor, and a reference weight that follows the cat.** The
  median of the last seven weighed visits; once three unambiguous visits back
  it, it replaces the hand-entered weight for matching (the entered one is kept
  and can be restored). The matching tolerance and ambiguity margin are
  adjustable in the Pets tab. Pets can be created on a box with no camera, and
  a pet's weight can be entered in the panel.
- **T6: Reset Bag Counter, privacy-mode switches and camera pan/flip buttons**
  (naigai). Pan and flip run three small helpers on the device; their source is
  included and a test rebuilds them byte for byte. Confirmed by their author on
  firmware 929/951 only.
- **T4: Finish Litter Calibration** (yukiinagato, upstream PR #48).
- **W7H: Deep Clean and circulation-pump reset**, with stage and result sensors
  (AlexMorbo, upstream PR #54). Deep Clean asks for confirmation in the panel.
- **The device's timezone follows DST** (lucamzanon, upstream PR #47). A device
  whose offset comes from its locale is pushed the new offset when the clock
  changes; a manual override is left alone. The check runs every five minutes
  and talks only to the device.
- **Pause a feeder's plan without deleting its meals** (dernassesmart): a
  Feeding Schedule Active switch, also in the schedule editor. One-off feeds
  still fire while paused.
- **Per-hopper planned and manual dispense sensors** on the dual-hopper feeders
  (PineappleEmperor). Planned reads 0 while the plan is paused.
- **Feeder HTTP event codes 6 (eat over) and 24 (pet recognised)** are named,
  graded `inferred` (dernassesmart).
- **A refill ring is vouched for on `dev_package_auth`** instead of answered
  with an empty object (AlexMorbo).
- **The live traffic log can be filtered by device** (strxno).

### Fixed

- **The device MQTT broker starts with its TLS listener on amqtt 0.12**, the
  version the image now installs. Its TLS hook called amqtt's
  `_create_ssl_context` the way 0.11 defined it, and the broker, then the whole
  add-on, failed on every start with `--mqtt-tls`. A test now starts the
  broker with its TLS listener and completes a handshake.
- **The stitcher no longer deletes its sources before the joined clip is in
  place and recorded.** It now verifies, moves, records, then deletes; a
  failure keeps the chunks. Late chunks for an already-stitched episode make a
  second clip instead of an orphan file, and a kept outlier is never
  overwritten.
- **Commands queued for a device that is away expire.** An action (feed,
  clean...) older than 60 s is dropped when the device returns, with a log
  line, instead of all running at once; settings writes are kept and collapsed
  to the latest per field. The queue holds 64 entries at most.
- **Home Assistant marks every entity unavailable when the add-on stops or
  crashes**, through a shared status topic with a last will.
- **The sound and device-deletion handlers read the right app keys**: custom
  sounds no longer raise on every poll, and deleting a device removes its
  entities from Home Assistant.
- **A pet's last visit duration is filled for HTTP devices** (Chris), and **a
  pet's visits are counted from the visit summaries** only (strxno).
- **Stopping the add-on fits the Supervisor's ten seconds**: every runner's
  shutdown drain is bounded (dernassesmart).
- **The MQTT broker is attached to the panel before the panel starts**; it was
  changing a started app, which aiohttp 4 will refuse.
- **Every event lookup is indexed**, and the start-up backfill pages through
  the table instead of loading up to 100,000 rows each start.

### Project

- **Images are published only from a `v*` tag**, after the tests pass on that
  commit, and no longer on every push to `main`.
- **Pull requests build the image only when they change what it is built
  from** (`Dockerfile`, `requirements.txt`, `pyproject.toml`).
- **The test suite is warning-free and fails on any new warning**; two flaky
  tests were made deterministic.

## 2.2.2 — 2026-10-25

- **Rolling back (or re-flashing) a patched T3/T4/D4 no longer waits forever on
  a device that is on MQTT.** The job's nudge goes out on the HTTP heartbeat,
  and the offer is an HTTP reply, but a patched device on MQTT stops polling the
  heartbeat. A D4 armed for rollback sat connected with the nudge uncollected
  and the card stuck on "waiting for the device". Arming a job now closes the
  device's MQTT session, and the broker refuses it until the job ends, so it
  falls back to the heartbeat and is told there. Re-arming or cancelling also
  no longer leaves extra nudges queued.

- **Every patched T3/T4/D4 now shares one broker name, so local MQTT needs one
  DNS record instead of one per device.** The firmware builds its broker name by
  putting the product key in front of a fixed Aliyun domain, so a key per device
  meant a record per device. Every patched device is now handed the same key,
  `petkit-local-mqtt`, and dials
  `petkit-local-mqtt.iot-as-mqtt.eu-central-1.aliyuncs.com`. Point that name at
  the HA host once; with `petkit-local-http` → `127.0.0.1` for the unpatched
  ones, those two records cover any number of devices. The broker tells devices
  apart by their device names, which were always unique, and the firmware card
  shows the shared name. A device patched with 2.2.0 or 2.2.1 keeps dialling its
  own name until it next asks for credentials, which it does when it boots, so
  keep its record until the card shows it connected, then remove it.

## 2.2.1 — 2026-10-24

- **The upstream server and DNS fields are no longer hidden while proxy mode is
  off.** They govern every call this app makes to PetKit's cloud — including the
  firmware fetch added in 2.2.0 — but the Setup tab only showed them with proxy
  mode on, so fetching firmware on a LAN that redirects PetKit's names (the very
  setup that needs the DNS override) left nowhere to set it. Both controls are
  shown always now; only the live upstream status and the blocked-attempts table
  stay tied to proxy mode.

- **A firmware fetch that would loop back to this app now says so, before it
  tries.** On a LAN that points PetKit's names here, the add-on's own lookup
  resolves here too, so the fetch dialled itself on 443 — the MQTT port, not an
  HTTP API — and failed with an opaque connect error. It now checks first, and
  when PetKit's name resolves only to this host it refuses with one line naming
  the setting to change and a resolver to use. Skipped when a DNS override is
  already set: that resolver, not the system one, is then what the fetch asks.

## 2.2.0 — 2026-10-24

- **Groundwork for local MQTT on the ESP32 models (T3/T4/D3/D4/D4S): a firmware
  CA-swap patcher engine.** These models trust exactly one root for MQTT TLS,
  embedded as PEM text in the firmware, and build their broker name from the
  product key — so unflashed they can only be served over HTTP (the
  `esp32_http_only` path), where a command waits out the ~10 s heartbeat that
  MQTT would deliver at once. `patchers/firmware.py` swaps that one embedded
  root for a CA we hold the key to, leaving the image otherwise byte-identical
  and TLS verification intact: the trust anchor moves, nothing is disabled. It
  sizes a 2048-bit CA to the firmware's exact cert slot (CRLF-framed, DER length
  tuned to the byte), verifies the stock image's own segment checksum and
  appended SHA-256 before touching it — a corrupted download is refused, not
  re-signed into one that looks valid — recomputes both after the swap, and
  checks the result differs from stock in the slot and those two fields and
  nowhere else. Proven byte-for-byte: fed a real D4 1.267 image and a
  known-working third-party patched image's CA, it reproduces that image's exact
  MD5. The same party's patched T4 1.652 verifies as intact and has the D4's
  layout to the byte (six segments, hash appended, a 1280-byte CRLF slot), so
  one CA fits both. `issue_server_cert` mints the matching broker leaf (CN and
  SAN = `<productKey>.iot-as-mqtt.<region>.aliyuncs.com`).

- **Flashing the ESP32 CA swap from the panel, and rolling it back.** The
  Patchers tab now has a card for a T3, T4 or D4. **Fetch from PetKit** asks
  PetKit, signed as the device, for its model's current firmware, checks every
  module against the size and MD5 PetKit gave, and stores it with a patched
  `userbin` beside it. **Flash patched** arms a job: `dev_ota_check`, which
  has only ever answered "no update", offers that release with URLs pointing
  here, and the device is nudged through its heartbeat (or takes it when it
  next boots). `dev_ota_start` and `dev_ota_complete` are now recorded against
  the job instead of being stored as unknown events. **Roll back to stock**
  serves PetKit's image, kept verbatim, the same way. A job is one pass: the
  device's other firmware partition keeps what it ran before, as the
  bootloader's fallback. Proxy mode no longer replaces an armed offer with its
  own "no update". Not yet flashed onto a device by this code.

- **A patched T3/T4/D4 now reaches the local MQTT broker.** Once its firmware
  has been flashed `patched` from the Patchers tab, the device is handed its
  own broker name instead of the `petkit-local-http` placeholder, and the
  broker presents a certificate — signed by the same CA its firmware now
  trusts — whenever a device asks for a `*.iot-as-mqtt.*.aliyuncs.com` name by
  SNI (`mqtt/broker.py`). Point that name at this add-on in your DNS (the
  firmware card shows it and whether it resolves here) and the device connects
  over MQTT, with commands pushed in under a second instead of waiting out the
  ~10 s heartbeat. Every other device — unpatched ESP32, or a Linux model
  trusting the self-signed `broker.crt` — is unaffected. A device with a flash
  job still armed is kept on HTTP until it finishes, since that is where the
  OTA is delivered. HTTP remains the bootstrap, the fallback and the only
  transport an unpatched device has; MQTT is the upgrade the patch unlocks.

## 2.1.7 — 2026-10-24

- **A D4 no longer shows six entities it can never fill.** Food in Bowl, Food
  Bowl Level, Amount Eaten, Eating, Device Status and Battery Installed came
  from PetKit's cloud vocabulary; a Fresh Element Solo has no bowl scale and
  no eating detection, and its own report carries no work state and no
  `batteryPower`. None of the six was in any of 77 state reports or the meal
  reports of two D4s (fw 1.267, captured 2026-10-23/24). They are cleared from
  Home Assistant, not just left unannounced.
- **Battery Voltage on a D4**, a diagnostic sensor in millivolts from the
  `batV` its state reports carry. Two D4s read about 3.86 V and 4.67 V. Only
  a meal report used to put the value into the feeder's state, so the hourly
  state report never refreshed it.
- **Last Feed moves only when food is dispensed.** On the camera feeders a
  cat finishing its meal (`eat_over`) counted as a finished feed, so Last
  Feed jumped to whenever a cat walked away from the bowl.
- **A restart no longer blanks a feeder's Times Dispensed, Total Dispensed and
  Last Feed.** They were summed in memory from the day's meal reports, so every
  add-on update showed them unknown until the next meal, hours away on a
  feeder that eats three times a day. They are now rebuilt from the event
  store at startup, as a T4's Times Used already was; Last Feed from the
  newest feed on record, even if it was yesterday's.

## 2.1.6 — 2026-10-23

- **A device that comes back after a restart is available in HA again.**
  Every device starts offline, and a model on HTTP whose first contact was a
  heartbeat (a T4 or D4, every 11 s) stayed unavailable in Home Assistant
  until its next state report, up to an hour later. The heartbeat marked the
  device online itself, so the request middleware saw no change and never
  published availability. Only a device that happened to poll before the HA
  broker connection was up came back at once.

## 2.1.5 — 2026-10-23

- **Home Assistant event entities fire** (shinn-y, upstream PR #26). HA reads
  an MQTT event's rendered payload as a JSON object carrying `event_type`, and
  discovery templated the bare string out of it, so every event was rejected
  and every event entity sat at unknown. The payload is now passed through,
  its other keys become the event's attributes, and those attributes are the
  decoded `content` with the transport envelope stripped, never the raw MQTT
  `params` with the device's signed `XDevice` in them. Each entity's
  `event_types` is derived from the codes table, so a newly mapped event
  cannot be dropped for being undeclared.
- **Event entities fire for a device on HTTP too.** A T3, T4 or D4, or any model
  before it reaches the broker, reports an event as its numeric code (`10` is
  a litter-box visit), and that code is what fires. No entity declared one,
  so HA dropped every such event after the fix above as before it. Each event
  entity now also lists the codes of its own device category, so on a T4
  the Toilet Event fires with `event_type` `10`, the Cleaning Event with `5`,
  and so on.
- **Scheduled feeds fire at the right local time** (Balint Toth, upstream PR
  #30). The firmware sets its clock's timezone from the `time` of
  `dev_state_report`, which was always sent at `+0000`, so a UTC+2 feeder ran
  every scheduled meal two hours late. It is now sent at the device's own
  offset.
- **The schedule editor's weekday toggles work on a feeder, and typing a time
  no longer jumps** (Balint Toth, upstream PR #31). A feeder group keeps its
  days in `re`, and a toggle wrote a `repeats` key the device never reads. A
  time field whose minute was 00 repainted the card after the first digit of
  the hour, so 12 was stored as 01.

- **The W7H fountain's controls now match the official app** (AlexMorbo,
  upstream PR #39), checked against a capture of PetKit's app driving a real
  W7H (firmware 456) on 2026-10-04, every screen of it. The protocol facts are
  graded `confirmed` in `events/codes.py`.

- **Water Change is gone, because it crashed the fountain.** The button sent
  `start_action: 5`. The app has no control that sends it, and on a real W7H it
  brought the device down three times out of three: the MQTT session dropped
  within 8 ms, the watchdog rebooted it (`reboot_reason=3`), and it came back
  30-75 s later. The value is now recorded as a known crash and nothing can
  build it. The panel also stops running litter-box actions on a W7H by name:
  several of them send values the W7H accepts but its app never uses. The
  scheduled water change (Auto Water Change, its time and cycle) is unchanged.

- **New Drain button** (`start_action: 3`, the app's "Drain"). As in the app,
  the FlowLift module stays raised after a Drain until you run Refill, so the
  panel asks before running it. Flush is
  relabelled "Drain & Flush", the app's name for it. Refill (`2`) is now
  confirmed rather than inferred.

- **W7H Drain & Refill Cycle and Drain & Flush Cycle run 1-7 days**, the
  official app's range for both pickers (fw 456). They were 1-30.

- **Fountain Time and Sleep Time are minutes, 1-60.** They were hours, 1-24. The
  app's pickers run 1-60 minutes and it was captured writing 15, 28 and 60.
  **Volume** now runs 1-9, the app's slider, instead of 0-9.

- **Do-not-disturb windows can be set from Home Assistant.** Three new text
  entities, Quiet Refill Hours, Quiet Signal Lights Hours and Quiet Voice
  Prompts Hours, take `HH:MM-HH:MM` (e.g. `22:00-07:00`; comma-separated for
  several, empty for none) and send it in the exact shape the app does. They
  show the same window as the panel's schedule editor. "Quiet Water Level
  Alerts" is relabelled "Quiet Signal Lights", which is what the app calls it.

- **Controls the app does not have are removed from the W7H, and cleared from
  Home Assistant**: Heater, Do Not Disturb, Vomit Detection, WiFi Status Light,
  Power Off and Power On. Each had a firmware handler but no screen in the app.
  Their discovery configs are now emptied, so they disappear from HA rather than
  lingering as orphans. The read-only Heater Installed sensor stays.

- **A W7H is no longer served invented settings.** It was seeded with the
  fountain family's defaults, including `fountainMode: 0` (do not flow) and
  `addWaterSwitch: 0` (auto refill off). A W7H reports no settings of its own,
  so those values were never replaced, and they went back to the device as its
  configuration on every `dev_device_info`. New W7Hs get no seed. On existing
  ones, any stored value still equal to its old seed is dropped once. A value
  you set yourself is kept, unless it happens to equal the old seed. Those
  controls read unknown until set. The same one-time cleanup drops the stored
  values of the removed controls, and a volume of 0.

- **A device that opens with MQTT 5.0 is refused at once, not after ten
  seconds** (AlexMorbo, upstream PR #41). T6 firmware 951 sends a v5 CONNECT.
  The broker speaks only 3.1.1 and refused it with a 3.1.1 CONNACK, which a v5
  client cannot parse (v5 adds a property length after the reason code), so the
  device sat out its own connect timeout instead: 10.2 s measured on the wire
  against a real T6, where PetKit's cloud refuses the same client in 0.7 s.
  That timeout is most of the window in which the box has no MQTT session and
  its commands wait for the HTTP heartbeat. The refusal is now sent in v5 shape
  (reason `0x84`, Unsupported Protocol Version), so the client's fallback to
  3.1.1 fires immediately. MQTT 5 is still not spoken; every other CONNACK is
  unchanged.

- **Proxy mode now teaches Home Assistant the settings you change in PetKit's
  app** (AlexMorbo, upstream PR #40). A W7H reports none of its settings, so
  its controls only ever showed what was last set from HA. With proxy mode on,
  every setting the cloud sends the device (`property.set` over MQTT, and the
  `settings` block of a proxied `dev_device_info`) is now recorded the same way
  an HA write is, and the entities and the panel's schedule editor update,
  do-not-disturb windows included. Only fields the device has a control for are
  kept, the cloud's `timezone` is ignored, and the device receives exactly what
  it did before. `dev_device_info` only fills settings never set, so it cannot
  undo a change made from HA while proxied. This applies to every model, though
  only the W7H needed it. Each learned value is logged (`learned
  <field>=<value> from ...`). Nothing changes with proxy mode off.

- **Fresh Element Gemini (D4S) support** (Ellie, upstream PR #43). A live
  D4S (fw 1.198) completed provisioning on the flat credential block and fed
  one portion over the HTTP heartbeat when sent `amount1`/`amount2`, so it now
  gets both: the flat `dev_iot_device_info` the T3, T4 and D4 get, and the
  dual-hopper feed buttons, portion numbers and `a1`/`a2` schedule of a D4SH.
  It is named a Fresh Element Gemini, not "Feeder D4s". Unlike the D4 it is
  not kept on HTTP by `esp32_http_only`, for want of evidence that it builds
  its broker name the way they do. The Provision tab no longer points at a
  hosted provisioning page when Home Assistant is plain HTTP.

- **A retried event is counted once.** A device that gets no answer to an
  event report sends the same one again, and the event store kept one row
  for it, but Times Used (T4), Times Dispensed and Total Dispensed (feeders)
  moved once per retry, the HA event entity fired again, and the counts then
  dropped back after a restart, which re-counts the stored rows. A report the
  store already holds now updates its row and nothing else, on either
  transport.

- **A feeder posting its schedule back over MQTT no longer wipes one-off
  feeds or shifts meal times.** The schedule was stored exactly as the device
  sent it, which dropped the pending one-off feeds (only this add-on holds
  them) and the marker that says meal times are in seconds; without that
  marker, a schedule whose meals all fall before 00:24 was taken for an old
  minutes-based save and every time was multiplied by 60. The posted meals
  now replace ours with both kept, and anything that is not a schedule is
  ignored.

- **A D4H's camera no longer crashes when it is watched** (upstream issue
  #38). Its `main.flv` overflows a fixed 200 KB buffer in the device's stream
  server, which then stays dead until the feeder is power-cycled. A D4H is now
  republished from `main.ts`, which does not use that buffer and carries
  audio, and the periodic stream check reads every model's `sub.flv` rather
  than its main stream.

- **A D4H holding back a meal because the bowl is full reads as a skip**
  (upstream issue #36). It reports that as `result: 8` with `err_code: 10`,
  and the Timeline read the `result` alone: "Feeding failed (nothing
  dispensed)" on every meal the feeder rightly skipped. It now reads "Feeding
  skipped (bowl not empty)".

- **A D4H no longer gets four entities it can never fill** (upstream issue
  #36): Device Status, which reads a work state the D4H does not report, and
  the D4SH's three IR readings (`ir_b_1`, `ir_b_2`, `ir_c`), where a D4H sends
  a single `ir`. They are removed from Home Assistant, not just left
  unannounced. A D4SH keeps its IR readings.

- **A command sent right after a batch is no longer dropped.** A device on
  the HTTP heartbeat ignores a command stamped no later than the last one it
  ran, and a batch of commands is stamped a second apart into the next few
  seconds. A command on the following poll was stamped at that poll's own
  time, could fall inside the batch's range, and was dropped by the device
  while reported delivered. Each poll now starts after the last stamp sent.

- **Docker: days start at local midnight** (upstream issue #7). The compose
  container had no timezone, so it ran on UTC: Times Used reset, and the
  Timeline's "today" began, hours off midnight. Set `TZ` in `.env` (see
  `.env.example`); unset, it stays UTC as before. The add-on is unaffected.

## 2.1.4 — 2026-10-23

- **A litter box without a camera names the cat by weight.** A T4 cannot
  recognise a pet, and PetKit's cloud matched its visits by weight on its own
  side. A visit summary that names no pet we can prove now goes to the pet of
  nearest weight (a pet's `weight`, in kg), if it is within 15% of that weight
  (500 g at least) and no other pet is within 300 g of being as near; anything
  else stays unnamed rather than guessed. Each pet's own device then fills
  from its visits, as on the camera models.
- **Last Pet**, a new sensor on every litter box: the pet the last visit was
  credited to, by the device's own recognition or by weight. A visit nobody
  could name clears it.

## 2.1.3 — 2026-10-23

- **Food Low reads the right way round** (Nikola Milojević, upstream PR #27).
  A feeder's `food` says food is present: a YumShare Solo holds 2 when full,
  a D4 holds 1, and both report 0 only when empty. Bound straight to it, the
  problem sensor showed every full hopper as low. It now reads a `foodLow`
  derived from `food == 0`.

## 2.1.2 — 2026-10-23

- **Import a device's configuration.** Setup → Import configuration (and
  `POST /api/import`) takes PetKit's own replies to a device — signup, device
  info, feeding or cleaning schedules, light and quiet-hour ranges, the Pura
  Air — and stores each where that endpoint is answered from, creating the
  device if it has not registered yet. Done before a device is redirected, it
  keeps everything it had: a litter box adopts whatever settings it is served
  at boot, so without it a T4 took this app's defaults, and a feeder fetching
  an empty schedule stopped feeding. See *Importing a device's configuration*.
- **A Pura Air is found in PetKit's reply to a T4.** PetKit nests the spray in
  `dev_k3_device_info` under `k3Device`, with its parameters in `k3Config`
  (proxied 2026-10-22); read flat, the reply described nothing, which is why
  *Import from PetKit* paired nothing on a T4 (issue #17). Both shapes are read.
- **A D4's meal reports keep their content.** The feeder wraps `content` and
  `state` of its `dev_event_report` in one more pair of quotes, unescaped, so
  both decoded to nothing: every meal arrived with no amount, result or error
  code, the day's feed totals never moved, and the feeder's state was never
  refreshed from them. Undone now, after a field has failed to parse as it is
  (two D4s, fw 1.267, proxied 2026-10-22).
- **Two more T4 event codes.** `12` is the end of a levelling cycle and `19`
  opens every odor-removal cycle on a box with a Pura Air linked, both seen on
  the wire from a T4 (fw 1.652). They read "Event 12"/"Event 19" before.

## 2.1.1 — 2026-10-22

The first release of the junekiwi fork: upstream 2.1.0 plus the fixes below,
for a Pura Max (T4) and Fresh Element Solos (D4) kept on HTTP. Images are
published as `ghcr.io/junekiwi/petkit-local`.


- **The T3, T4 and D4 are kept on HTTP, deliberately.** Their firmware ignores
  the `mqttHost` it is handed and dials a broker name built from its product
  key, and trusts no certificate but its own GlobalSign root: a T4 and two D4s
  given PetKit's own replies (proxied, 2026-10-22) dialled
  `<productKey>.iot-as-mqtt.eu-central-1.aliyuncs.com` every time, and refused
  any other certificate with `unknown ca`. No broker of ours can serve them
  unflashed, and handing them a key of ours does worse than fail: Aliyun answers
  every name under that domain, so it sends the device to PetKit's real broker
  with credentials it does not know there. They now get the fixed key `petkit-local-http`,
  whose name one DNS record points at 127.0.0.1; refused, the same three devices
  retried for about a minute and then polled the HTTP heartbeat for good, with
  every command arriving there. Proxy mode hands out the same key. The new
  option `esp32_http_only` (default on) turns it off for a reflashed device.
- **The D4 is answered flat too, and gets its settings at signup.** PetKit's
  `dev_iot_device_info` to two Fresh Element Solos (fw 1.267) is flat like a
  T4's, and its `dev_signup` carries the settings block, which that model does
  not otherwise fetch until a setting changes. Both now match, and the D4's
  settings carry the `factor: 10` and `lightRange` PetKit sends it.
- **Single-hopper feeders schedule with `a`, not `a1`/`a2`** (Balint Toth,
  upstream PR #29). Sent `a1`/`a2`, a YumShare Solo runs the feed cycle and
  dispenses nothing. The D4 is covered as well, and PetKit's own `dev_feed_get`
  to a D4 (fw 1.267, proxied 2026-10-22) carries a lone `a` per meal and in
  `latest[]`, so the shape is confirmed for it too.
- **A Pura Air's liquid and battery reach Home Assistant from an HTTP parent**
  (Nikola Milojević, upstream PR #28, issue #21). A T4 on the heartbeat
  reports them only inside `dev_state_report` and `dev_event_report`.
- **A T4's Times Used is counted from its visits** (Nikola Milojević, upstream
  PR #32). The firmware reports `litter.usedTimes` as a constant 0.
- **The ESP32 litter boxes (T3, T4) get their MQTT credentials flat.** Every
  model was answered with the `ali`-wrapped block on all three
  `iot_device_info` endpoints. PetKit's cloud answers a T3 (fw 1.491) flat, no
  `ali` key (proxied capture, issue #35), and a stock T4 (fw 1.652) handed the
  wrapped block kept re-running signup and `dev_iot_device_info` instead of
  settling (#33); answered flat, it settles. Only `t3` and `t4` change: the
  ESP32 feeders and everything else keep the wrapped block a D4SH capture
  showed, since nothing says otherwise for them.

## 2.1.0 — 2026-08-12

The YumShare Dual-Hopper (D4SH) camera feeder is now confirmed working, and most
of this release is what that took: real feed schedules, custom sounds, its camera
recording, its event codes, and a pile of routing and response-shape fixes found
against live captures. It also adds two-way talk — the panel's microphone to the
device speaker — and models the single-hopper YumShare Solo (D4H) as its own
thing rather than a Dual-Hopper with a hopper removed.

- **Two-way talk (intercom).** A new device patcher installs a local audio sink
  so the panel's microphone can reach the device speaker — real two-way audio
  without PetKit's cloud, which routed talkback through Agora. Listening already
  came from the local camera stream; this is the missing half. The panel
  transcodes the browser mic to the device's format and streams it to a small
  listener the patch installs, which hands it to the firmware's own audio player.
  Verified end to end on a live D4SH. Half-duplex by design (the echo
  cancellation lived on the cloud path), and the listener is unauthenticated on
  the LAN while the patch is applied — apply it on a trusted network only.

- **The YumShare Solo (D4H) is modelled as a single-hopper feeder** rather than a
  Dual-Hopper with one hopper taken away. It gets one hopper-level sensor reading
  its singular `food` field and keeps the family's Food Low sensor, where the
  Dual-Hopper gets two hopper levels and per-hopper feed controls. This is
  inferred, not measured — no D4H has ever reported to the add-on — so it bets
  the device reports like a plain single-hopper feeder; every guessed site says
  so in the code and points back to the Dual-Hopper shape for when one is
  captured.

- **HTTP event codes are read per device category.** The same `event_type`
  number means different things on different hardware, so it is now mapped per
  category: feeder `3`/`4` (feed started/over) and the camera-feeder snapshots
  `5` (eating started), `7` (motion) and `8` (pet appeared); fountain `5`/`6`/
  `20`/`24`; and litter BLE-relay `51`/`53`. The feeder snapshot numbers are
  graded inferred — the firmware does not carry the number as a literal, so they
  were read from the recordings attached to each event, not confirmed against the
  binary. A value with no mapping stays a number rather than borrowing another
  category's label.

- **Devices can be deleted from the panel**, with their Home Assistant entities
  cleaned up instead of left orphaned. A device's IP is now learned from its
  event and state reports — which is what the patcher and camera features need to
  reach it — and event snapshots appear in the panel's live log.

- **A camera feeder stopped recording its feeds.** 2.0.x renamed the recording-
  window field it serves from `cameraMultiNew` to `cameraMultiRange`, on the
  theory that `dev_multi_config` used a different key than `dev_device_info`.
  It does not: the D4SH parses the window with `pk_parse_cameraMultiNew_func`,
  which keys on `cameraMultiNew` and stores it internally as `cameraMultiRange`
  — so serving the internal name reached no parser, the window stayed empty, the
  camera never armed (`cameraStatus` 0), and every feed reported `media: 0` and
  uploaded nothing. Restored to `cameraMultiNew`; confirmed live on a D4SH that
  the camera re-arms and feeds record and upload again. Litter boxes and the W7H
  fountain keep `cameraMultiRange`, which is right for them.

- **A feeder's scheduled meals fired two hours late (or on the wrong day)
  because we told it the wrong timezone.** A device that only ever got a zone
  NAME over BLE (`locale: "Europe/Warsaw"`) and never a numeric offset reports
  that offset as `0`, so a box plainly in Warsaw told us it was in UTC — and we
  served UTC straight back in `dev_device_info`, leaving its clock two hours
  behind. The offset is now recovered from the zone name the device itself
  reports, which is unambiguous and — unlike a number frozen at provisioning —
  stays correct across DST. Separately, the panel's timezone push only ever
  went over MQTT, so for a feeder that talks HTTP it was a silent no-op; it now
  falls back to the heartbeat queue like every other command, and the value
  stays a JSON string (a number is a no-op in the firmware's parser).

- **Feeder meal times were being sent in the wrong unit — a meal set for 18:02
  fed the cat at 00:18.** A meal's `t` counts SECONDS since local midnight on
  the wire (the cloud's `n_46560` fires at 12:56:00 — confirmed against 21 real
  responses captured 2026-08-12); the schedule editor stored MINUTES. Schedules
  saved with the old editor are converted once, automatically. `dev_feed_get`
  now also mirrors the cloud's bookkeeping exactly: `latest` lists only feeds
  firing today or tomorrow, `nextTick` is the last listed feed's countdown (or
  the cloud's 86340 constant when nothing is coming up), and `itemJsonString`
  is serialized with the cloud's own key order — so what the feeder fetches
  after a schedule change is now indistinguishable from the cloud's answer.

- **A device that has never had a PetKit id can now register.** A device is
  given its id by PetKit at first registration and repeats it forever after;
  one that never reached PetKit has nothing to repeat, and was answered with
  a 400 it would retry against forever. Second-hand units sold as "broken"
  are often exactly this. It now gets an id derived from its MAC — the same
  one every time, so a retry does not register a second device, and it
  survives a lost `devices.json`. Ours open with `4` where PetKit's open
  with `3`, so the two can never be confused. A blank serial number is fine
  too. Only a device offering no stable identifier at all is still refused.
- **Reset N50 from the panel now records the replacement date.** The panel and
  Home Assistant reached the same button through two different code paths, and
  only Home Assistant's recorded anything. The N50 has no field in any device
  report, so that record is the countdown's only possible source — pressing the
  panel button sent the device command and changed nothing visible. Both
  request forms now go through one handler, and a test holds them to the same
  side effects.
- **A cleaning cycle that stops because the bin is full no longer reads
  "canceled (kitten mode)".** `result: 4` is a full bin — it appears only
  alongside `err: "full"`, on two device families. The kitten-mode label had
  borrowed that slot as a lookup constant for a different case (`result: 3`
  with a `kitten` flag), which still reads correctly.
- `result` values outside the cleaning table are no longer given a cleaning
  cycle's vocabulary. The same field carries a different meaning per event —
  a BLE relay's `1` is not "terminated" — so an unmapped value stays a number.
- Proxy mode no longer confuses two different things both called `capability`:
  the upload credentials in an STS response and the cloud-storage window in
  `dev_device_info`. Matching on the key alone replaced one with the other.
- New proxy option, off by default: **Keep recording locally**. An expired
  PetKit subscription arrives looking like a valid configuration and silently
  stops a camera recording; this answers with our own standing window instead.
  Off by default because an expired window is a fact about someone's account,
  and overriding it is a decision rather than a transport detail.
- **A Purobot Ultra now reports its bagging mechanism.** Six fields it sends in
  every single state report were read by nothing — bag state, packing, bagging,
  seal door, bin store and bags left. They are published raw and marked
  diagnostic, because nothing names what their values mean and a label here
  would be invented. `t6` only; no other litter box has the hardware.
- The add-on now says in its log where it keeps persistent state, or warns
  loudly that it is keeping none. That distinction is invisible until a restart
  loses something, and the patcher list is the part that cannot be rebuilt from
  the device afterwards.
- The contributing guide's warning about captures now names what is actually in
  them: a Purobot Ultra puts a cartridge credential in every state report, every
  camera event carries the key its media is encrypted with, and the Wi-Fi block
  rides along with every event rather than only the state reports.
- **A W7H's schedules exist.** The fountain was served an empty
  `dev_multi_config` and so had no schedule editor at all — the card simply did
  not appear. It now gets the seven ranges its firmware reads, five of them
  confirmed by watching PetKit's own cloud write them. Two more are real fields
  the firmware knows and no capture has ever shown a value for, so they are
  deliberately still not sent: this reply is repeated on every poll, and an
  invented window would overwrite the owner's on every one of them.
- The fountain's drain and flush times moved into the Schedules card, next to
  the periods. They were under Controls, which described where we store them
  rather than what they are.
- **A device's timezone can now be set from the panel, and it actually moves the
  clock.** Until now a box provisioned before the Bluetooth payload carried a
  timezone burned UTC into its video watermarks until it was provisioned again;
  the documentation said that was the only way. It is not — a `property.set`
  does it at runtime, provided the value is sent as a **string**, which is what
  the firmware's parser reads. Verified on hardware: as a number nothing
  happened; as a string the watermark moved within half a minute. Devices tab →
  Timezone. The device reports back to one decimal, so 5.75 reads as 5.8.
- **"Times Dispensed" and "Total Dispensed" finally hold a value.** No feeder
  reports those totals — on PetKit's own service the cloud sums them from the
  feed events, so being the cloud means doing the same. They count per day,
  following the device's own reading of the date, and a jammed feed that
  dispensed nothing counts as nothing. A dual-hopper reports per hopper, and
  both are counted. They also carry a statistics class now, so a midnight
  rollover is not recorded as the value falling.
- **"Desiccant Days Left" counts down.** The sensor and its Reset button both
  existed and nothing connected them; the pack has no representation in the
  device protocol, so the date we record is the only possible source.
- **A camera feeder should now upload what it records.** Three separate things
  stopped it, all reported independently from a D4H and a D4SH: the block that
  tells a device its cloud storage is active was sent only to camera litter
  boxes; the schedule that gates recording was sent in the wrong one of the two
  shapes that field family uses, so the device kept `camera: 1` while logging
  "camera not enable"; and the three upload enables a feeder needs were never
  seeded, which the firmware reads as off. Panel switches (below) push them to a
  feeder that is already running. Confirmed live on a D4SH: with the recording
  window fixed the camera re-arms and feeds upload again.
- **The CA patcher no longer leaves stale copies of our certificate behind.**
  Re-applying it used to be an error; now it replaces. That matters because the
  device anchors on the FIRST certificate whose subject matches, so an old copy
  in front of the current one fails verification while the right one sits
  further down, unread — indistinguishable from a broken certificate.
- The TLS certificate now names the address devices are actually told to upload
  to, not just the host's own detected IP. Those agree on a plain install and
  part company behind a reverse proxy, on a multi-homed host, or when the
  address is configured as a name. An existing certificate is never re-issued
  silently — that would invalidate the copy already patched into every device —
  but the add-on now says so in the log.
- A Timeline filter chip is hidden while it has no events and is not the one
  selected. With eight of them a row of permanent zeros ran off the edge of
  the card.
- **A feeder's and a fountain's events now form cards.** Grouping starts at the
  events allowed to head one, and feeding and drinking were not among them — so
  every meal arrived as three unrelated rows (`feed_start`, `feed_over`,
  `eat_over`) instead of one card, on both transports. The session id that ties
  them together was already correct and simply unused.
- **Feeding, Drinking and Cleaning are filter chips.** They belonged to no
  bucket at all, so those cards showed under "All" and were reachable from no
  other filter — a water refill could only be found by scrolling past it.
- **A card is headed by the time the device says, not the time we received it.**
  Only a toilet visit carries the field that was being read, so every other kind
  of card showed its arrival: on a reported T6, 14:20:19 for something the
  device and its own video watermark both put at 14:19:58.
- **The Debug view's timestamps follow the browser, like everything else on the
  page.** They were formatted in the container's timezone while the card above
  them used the reader's, so an install whose container runs UTC showed one
  instant twice, two hours apart, in adjacent rows.
- The two W7H time-of-day fields step by a minute instead of a second; every
  value they have ever carried is minute-aligned.
- **The Timeline no longer rebuilds itself out from under you.** It refreshes
  400 ms after every event and media frame, and it used to do that by replacing
  the entire view — so on an install with several talkative devices a playing
  video restarted constantly, "show N more steps" collapsed the instant it was
  opened, and the device dropdown closed under the pointer before anything could
  be selected. Cards are now reconciled by id and left alone when their contents
  have not changed, a video whose source is unchanged is carried across rather
  than re-created, and the filter counts are written only when they differ.
- **Changing one setting no longer erases the rest.** A write records only the
  field it changed, and both the device's `dev_device_info` answer and the Home
  Assistant state document substituted that stored dict for the seeded defaults
  instead of merging. So the first change to any setting cut the block the
  device reads as its whole configuration down to a single key, and left every
  other switch, number and select in Home Assistant reading "unknown". Worst on
  a fountain, which reports no settings of its own to refill it with.
- **`dev_upload_file_info` (non-v2) is now routed.** The D4SH calls this
  endpoint alongside v2 (4 requests in a capture), and it was falling through
  to the catch-all — so those media uploads never reached the pipeline.
- **`dev_iot_device_info` returns the ali-wrapped format.** The cloud returns
  `{ali: {...}}` for every device, including those calling the "ESP32" endpoint.
  The previous flat format was an assumption from localkit that no capture
  supported. D4SH reads `result.ali.mqttHost`, so flat = null MQTT host.
- **`dev_feed_get` nextTick is now relative.** Was `now() + 7200` (an absolute
  timestamp the device added another `now()` to, yielding ~56 years). The cloud
  returns `86340` (relative seconds). Fixed to `7200`.
- **`dev_attire_over` returns `1`, not `[0]`.** The real cloud returns an
  integer; the array was copied from an older unverified capture.
- **STS `deviceType` is per-device.** Was hardcoded 21 (T5); the cloud returns
  25 for a D4SH.
- **Camera feeder now has individual media switches.** `Enable Feed Video` (a
  one-way button) is replaced by `Feed Picture`, `Eat Video`, `Voice Prompt`,
  `Quiet Voice Prompts`, and `Do Not Disturb` — each confirmed as independent
  0/1 in a D4SH proxy capture.
- **`FEED_RESULT` codes 3 (blocked) and 11 (nothing dispensed) are mapped.**
- **Feeder error flags are labelled.** `blk_f` now reads "Food outlet blocked"
  instead of the raw firmware abbreviation. All 8 D4SH `err{}` keys are named.
- **12 missing feeder settings seeded** from a D4SH cloud capture, and
  `factor: 10` removed (cloud sends none).
- **Custom sound upload.** Camera feeders can upload audio files through the
  panel, select and play them on the device. `dev_sound_get` serves them with
  local download URLs instead of the previous empty list.
- **Feed and cleaning schedules sync from proxy mode.** A `property.set{feed}`
  or `property.set{schedule}` from the cloud is now stored locally and served
  back by `dev_feed_get` / `dev_schedule_get`.
- **`play_sound` button and `selected_sound` number** added for camera feeders.
- **`disturbMode` restored for camera feeders.** Was removed claiming "not in
  firmware", but a proxy capture proves the cloud sends it.

## 2.0.1 — 2026-08-11

- Fixed a race condition when applying patchers to two devices at the same time:
  staged files are now isolated per device, so one download can no longer
  overwrite another's.
- `surplusControl` (Surplus Level select on feeders) now sends the paired
  `surplusStandard` value the firmware expects, and uses the real wire values
  (0/30/60/80) instead of option indices.
- The panel's select controls no longer revert to the first option on repaint
  when the entity has no explicit `option_values` (affected `flow_mode` on W7H
  fountains).
- Hall switches (~20 internal mechanism diagnostics on camera litters) are
  hidden from the panel's State card by default.

## 2.0.0 — 2026-08-10

Mostly a tidying release: no new device support, no new entities, and — apart
from the port fix below — nothing a working install will notice. The version is
2.0.0 because one option is gone and a lot of code moved.

### A remapped port is honoured now

Changing the add-on's Network mapping for `80/tcp` — to 8080, or anything else —
left every device unable to reach the server. `dev_serverinfo`'s `apiServers` is
the only thing that tells a device where we are, and it was built without a
port, so it always said 80. Reported by @strxno.

The Supervisor knows the real mapping, so the address handed out now carries the
host port, and the media bucket follows its own `9000/tcp` mapping the same way.
A port mapped to nothing is reported in the log instead of being advertised
anyway, and a remapped MQTT port is reported too — that one cannot be fixed from
here, because the firmware dials it from its own build and no response overrides
it.

An explicit `api_url` is still used exactly as written. Prefer host 80 anyway:
a device redirected by DNS dials 80 with nowhere to tell it otherwise.

### `bucket_endpoint` is an option

It existed only as a command-line flag, so nobody running the add-on could set
it. Set it when uploads have to go through a different hostname, port or
TLS-terminating proxy than the API.

### `mqtt_host` is gone

Nothing ever read that option. The broker address a device is given is derived
per request from the address it reached us on, which is what lets one instance
serve devices that see it under different addresses. Setting `mqtt_host`
validated, did nothing, and looked like a broken add-on.

Updating is safe: a value left over in your options is ignored rather than
rejected — tested on an install that had one. Delete the line when you next
edit the options, or leave it.

### Fixes

- The panel's capture listing and device-log listing read every file on the
  event loop that also serves the devices. A large capture could stall the HTTP
  server and the MQTT bridge.
- A backend error rendered in the panel as "No devices connected yet", which
  told people with working devices to go and provision one.
- The panel's WebSocket retried every two seconds forever; it now backs off, and
  survives a malformed frame.
- Nine panel endpoints answered 500 instead of 400 to a malformed request body.
- Proxy mode could leak the sockets of a replaced upstream session.
- A failed video thumbnail answered 500, which the Timeline has no fallback for,
  so the tile broke instead of showing the poster still.
- A `number` entity that declares no bounds is no longer given 0..100 and told
  to refuse anything outside it.
- An optimistic write to a BLE accessory honours the section its field lives in.
- Face photos and the go2rtc config are written off the event loop.

### Installing no longer means building

The add-on pulls a published image now — one multi-architecture package on
GHCR — instead of compiling everything on your own machine. On a Raspberry Pi
that turns a first install from many minutes of building `cryptography` into a
download. `docker-compose.yml` uses the same image, and its two site-specific
values moved to a `.env` file so they cannot be committed by accident.

### Underneath

Eleven files that had grown past what anyone reads in one sitting were split
along seams they already documented — the BLE protocol, event ingestion,
redaction, the middlewares, startup, the device payloads, the BLE relay, the
command sink, the panel. The device layer no longer imports Home Assistant's.
There is an `ARCHITECTURE.md` now, which is what the README and CONTRIBUTING
point a human at instead of the file written for AI agents.

## 1.10.0 — 2026-08-09

Two settings maps arrived, built from captures of PetKit's own app talking to a
**Purobot Ultra** and an **EverSweet Ultra AI**, and a live Purobot Max Pro 2
was watched being configured through proxy mode. Between them they settle a
handful of things this add-on had been getting wrong, and unlock about twenty
settings it was already storing with no way to reach them.

### Avoid Repeat Interval was 60x too short

The field is named `autoIntervalMin` and carries **seconds**. Picking "5min"
asked the box for a five-second interval, and "2h" for two minutes. PetKit's app
was captured writing 300 at the UI's five-minute minimum and 7200 at its
two-hour maximum, which is the whole range.

The capture is from one model. The same field exists in the older ESP32 boxes
and nobody has read its unit there, so applying this reading to them is a
decision, not an established fact — but a field with one name having one meaning
is the better bet than leaving every camera box with an interval it never asked
for. If your box holds a value from the old list it will show as a bare number
until you pick one.

### Reset N50 could pack the waste on a Purobot Ultra

That button sends `start_action: 8`. On a Purobot Ultra, a single tap of the
app's **Pack** action sends the same value — and that model has no N50 cartridge
to reset in the first place. So the button is gone there, and the code it sent is
now behind **Pack Waste**, named for what it does. **Open Sealed Door** joins it,
also that model's own hardware.

Nothing changes on the other boxes. Their Reset N50 keeps behaving exactly as
before, which on the evidence is: no reply at all.

### The litter type is no longer invented

`sandType` was seeded as `0`, and there is no `0` — the app's picker gives 1
clay/ore, 2 tofu, 3 mixed. That seed was served back to the device as the litter
it is filled with. It now stays unset until the box says otherwise, and the
panel shows the name instead of the number.

### Settings that existed with nothing to press

Every litter box gains **OK Button Under Child Lock**. A camera one also gains
**Pet Detection**, **Wander Detection**, **Toileting Detection**, **Voice
Prompt** and **Quiet Voice Prompts** — five settings this add-on has been storing
and serving to the device since the beginning, with no control for any of them —
plus **Light**, **Power Off** and **Power On**.

An EverSweet Ultra AI gains seventeen. It had a camera entity and no way to
switch the camera off: **Camera**, **Video/Photo Upload**, **Microphone**,
**Microphone Indicator Light**, **Night Vision**, **Timestamp Display**, **Pet
Tracking**, **Voice Prompt**, **Quiet Voice Prompts**, **Volume** and **Voice
Language**, along with the same two power buttons.

Its two water-treatment schedules are settable now as well — **Drain & Refill
Cycle** and **Drain & Flush Cycle** in days, with **Drain & Refill Time** and
**Drain & Flush Time** as real clocks. These four were deliberately withheld
before: their names were known from the firmware but not their encoding, and a
number entity needs a range. The capture gives it.

Power is a service of its own, not a settings write. Two fountain buttons were
removed a release ago for writing `power` as a setting to a field nothing reads;
this is the thing they were reaching for.

### Schedules are editable, and were never really being served

The panel gets a real schedule editor: clocks and weekday buttons instead of raw
JSON. It covers the screen period, both do-not-disturb periods, the camera's
shooting period, the litter box's scheduled cleaning and deodorizing times, and
a feeder's meals — time, weekdays and a portion per hopper. The raw JSON is
still there under a disclosure, and it is still the only way to edit a shape the
editor does not know.

The feeding schedule's shape came out of the firmware rather than off the wire:
`it` was an empty list in every capture, so `pk_schmg_parse_schedule` in a D4SH
`ctrl` is what names the fields. One consequence worth knowing — the unit of a
meal's time is **inferred**. Minutes since midnight is what every other schedule
on these devices uses, but nobody has watched a feeder receive one, so if your
meals land at the wrong hour that is the reason, and saying so is the fastest
way to get it fixed.

A fountain gets no Schedules card yet. Its firmware reads five of these and the
app writes them, but the reply that serves them back is still open work, and
storing a schedule this add-on cannot answer with would be the confusing half of
the feature.

It also fixes something that was invisible: **`dev_multi_config` read nothing.**
It looked like it resolved a stored value against a default, and did not — every
device was handed the same hardcoded screen period and quiet hours on every
poll, whatever it had been set to. In proxy mode that meant a period set in
PetKit's app was undone by our next reply. What the editor saves is now what the
device is answered with.

Saving also pushes the change rather than waiting for the device to ask, the way
the real cloud does. Two shapes travel that path and they are not the same one:
a period is a JSON string that wraps its own key again, and the cleaning
schedule is a plain JSON string of its array.

**Nothing schedules itself for you any more.** A litter box that had never been
given a cleaning schedule was answered with three entries — 09:45, 13:45 and
18:45, every day — so this add-on was running your box on a timetable you never
chose and could not see anywhere. It also handed out quiet hours nobody picked:
00:40–08:40 for cleaning and 22:00–06:00 for voice prompts.

An unset cleaning schedule is now empty, the way an unset feeding schedule
already was. If you had Periodic Cleaning switched on and never set the times
yourself, set them now — the editor is right there.

The periods now default to **all day**: screen period, shooting period, voice
undisturbed period, detection period. All day means "always", so it restricts
nothing and decides nothing for you. Cleaning Do Not Disturb is the one
exception and starts empty, because there "all day" would mean the box never
cleans on its own.

A word on the litter box's schedule: **one array holds both jobs**, cleaning and
deodorizing, told apart by a `type` field that every source — this one included
— had recorded as "always 0, meaning unknown". The editor shows them as two
sections and saves the whole array, so editing one cannot delete the other. An
entry with a `type` nobody has seen is shown under "Other" and left alone.

A fountain has five of these schedules and gets none of them yet: the firmware
reads them and PetKit's app writes them, but the reply that serves them back is
still open work. Storing a schedule this add-on cannot answer with would be the
confusing half of the feature.

### Under the hood

Home Assistant `time` entities are supported, for any setting that is one point
in the day. The device stores seconds since midnight; HA and the panel both show
a clock.

The protocol tables record what these captures settled: the litter box's
`start_action` values as the app's own buttons send them, the litter enum, the
three time units that live side by side in one settings block, and weekday
numbering — which starts at **Sunday**, confirmed on two models. That last one
has never mattered, because every schedule shipped here repeats on all seven
days, and it is exactly how it would have gone wrong the first time somebody
picked one day.

## 1.9.0 — 2026-08-08

### A YumShare Dual-Hopper is asked for food in the field it actually reads

Pressing Feed on a D4SH ran a feed cycle and dispensed nothing. The command was
well formed and asked for nothing: its firmware compares its own model string
against `D4SH` and, in that branch, reads only `amount1` and `amount2` — one per
hopper. The plain `amount` we sent is not looked at on that model, so both
hoppers were asked for zero and the device reported exactly that.

Two per-hopper controls come with it. **Hopper 1 Portions** and **Hopper 2
Portions** set how much each dispenses, defaulting to 1 and 1 because that is
what PetKit's own app sends for its default manual feed. **Feed Hopper 1** and
**Feed Hopper 2** dispense from one and not the other, which is what the app
does by asking the other hopper for zero rather than by calling anything
different. Plain **Feed** still uses both.

Single-hopper feeders are deliberately untouched. A D4H divides `amount` by a
constant held in its own configuration before using it, so the 10 that path has
always sent is not ten portions and is not ours to reinterpret. Nothing in the
report speaks to it — the reporter has a Dual-Hopper, which never reads that
field.

**Cancel Manual Feed** now uses `feed_realtime_cancel`, the service the firmware
has for it, naming the feed being cancelled. It used to send a zero `amount`,
which on a Dual-Hopper lands in a field the device does not read. The ESP32
feeders keep the old form: that service was read out of the embedded-Linux
binary, and the D4, D3 and Feeder Mini run different firmware.

### The Dual-Hopper's state stops disappearing on its own main channel

A D4SH publishes its state over MQTT as `property/post`, and that path went
through a normaliser carrying not one feeder field — so every hopper level, the
bowl reading and the feeding flags were dropped there while working fine inside
events. Both transports now read the same report the same way, which a test
asserts directly against the payload from the report.

Device Status no longer shows a made-up `0`. The device sends no work state at
all, and the parser was defaulting one, so the entity displayed a value that had
never been reported. The fault block reaches both paths too; it was wired into
one.

New on both D4H and D4SH, and each named for how well it is understood:

- **Hopper 1** / **Hopper 2** — has food or empty. Not a percentage: the owner
  saw 2 and 0 and never anything between them, so an unexpected value shows as
  the raw number rather than being rounded into a story.
- **Bowl Surplus** — leftover food, with no unit, because nobody can yet say
  whether its one observed reading was grams, a percentage or a count. `-1` is
  the firmware's "not measured", which it sets as a feed begins.
- **DC Voltage**, four hall switches, three infrared readings and `door`, all
  diagnostic. The last four carry the device's own words: `door` read the same
  value through the lid being opened, both hoppers pulled and the battery cover
  removed, so whatever it is, it is not the lid — and calling it one would have
  been a confident lie about somebody's hardware.

Four controls are withdrawn from these two models: Food Low, Food in Bowl, Food
Bowl Level and Battery Installed. Each reads a field this hardware does not send
— it says `food1`/`food2` where they expect `food`, and `batV` where they expect
`batteryPower` — so all four could only ever read unknown. The backup-battery
voltage is deliberately not published either: it reads 0 with no batteries
fitted, which looks like a flat battery rather than an absent one.

Reported by @dscarr10, who also captured the official app driving the feeder
through proxy mode. That capture is what made the fix a reading rather than a
guess.

## 1.8.2 — 2026-08-08

### The empty `dev_ble_device` answer goes back to omitting `list`

1.8.1 started sending `list: []` to a device with no accessories paired, on the
grounds that PetKit's own cloud does. Owners have since reported that empty
array crashing devices, so it is out again: with nothing paired the reply
carries `nextTick` and no `list` key, which is the shape that ran for months
without the complaint.

The argument 1.8.1 made was from analogy — the cloud sends the empty array 234
times in one capture, therefore it cannot be what breaks a device — and the
field beat it. What is still not known is which models are affected or why the
cloud gets away with it; that needs a capture from someone it happens to, and
until then the code says so rather than claiming more.

`nextTick` stays in both shapes and is not implicated in any of this. It is the
half of 1.8.1 that fixed something real: without it, a parent with nothing
paired was told neither what to scan for nor when to ask again.

Both transports changed together. The HTTP handler and the MQTT `data_get`
answer the same question and have drifted apart once already.

## 1.8.1 — 2026-08-08

### `dev_ble_device` now answers exactly as PetKit does

Comparing our reply against a capture of the real cloud (issue #6) turned up two
differences.

With nothing paired we sent `{"result": {}}`, where PetKit sends
`{"result": {"list": [], "nextTick": 3600}}`. Omitting `list` rested on one
firmware log line — an empty array producing `ERR:...parse item NULL`, read as a
null dereference that aborts the boot chain — and that reading did not survive
its own evidence: the same capture has PetKit answering the empty array 234
times in one session, so every unaccessorised device receives it routinely.

It was not free, either. The omission took `nextTick` with it, so a device with
nothing paired was told neither what to scan for nor when to ask again. Nobody
decided that half; it fell out of a shared empty-response helper.

The accessory MAC is canonicalised where it is stored rather than by each
caller. Both existing callers did normalise, so nothing was broken — but a third
that forgot would have put `aa:bb:cc:dd:ee:01` on the wire where the cloud sends
`aabbccddee01`, and every lookup here would have carried on working, because
those compare canonical forms. The device would have been the only thing to
notice, by never finding the accessory.

## 1.8.0 — 2026-08-08

### The API is published on port 80 now — read this before updating

An ESP32 model provisioned with any other port gets onto Wi-Fi and then fails at
the server connection, tested repeatedly across two devices by @strxno, and one
pointed here by a DNS redirect dials 80 with nowhere to tell it otherwise. The
add-on publishes on host 80, and the compose example maps `80:8080`. Inside the
container nothing moved.

The auto-detected `api_url` moves with it, which is the same change and not a
second one: left at `:8080` the add-on would advertise a port it no longer
publishes. An explicit `api_url` is still honoured verbatim, and Home Assistant
keeps a port override set in Network across updates.

**Anyone already provisioned on `:8080` has that port burnt into the device**
and needs re-provisioning, or the old mapping set back by hand in Network.

### Ask PetKit for what only PetKit knows

An accessory's pairing secret and a pet's reference photos exist in one place —
the account — and until now the only way to get either was to read it off the
hardware or retype it from the app. Two buttons now ask for them directly: one
on a device's BLE card, one on the AI / Pets tab.

The request is signed the way the firmware signs its own. T4 firmware 1.652
carries both halves of it as adjacent format strings —
`id%snonce%stimestamp%utype%s%s` hashed, `id=%s&nonce=%s&timestamp=%u&type=%s&sign=%s`
sent — so this reproduces the header rather than guessing at it. Confirmed
against the real cloud: `dev_ble_device` and `dev_device_info` both answered
200 to a request built here, eleven seconds before the device asked for the
same two and got the same answer.

Two details that are easy to get wrong. The `type` field is hashed, so `T5` and
`t5` are different requests — the device's own spelling is recorded from live
traffic and persisted, because a restart that lost it would sign the next fetch
with our lowercase codename and be refused. And PetKit answers `704` when the
credential is one we issued rather than one it knows, which the panel says in
those words instead of reporting a generic failure.

Nothing is fetched on a schedule. This runs when a button is pressed and at no
other time — the add-on does not poll PetKit, and must not start.

A pet imports under a new local id with PetKit's own id bound to it as an
alias, because that foreign id is exactly what a box still matching against
cloud-cached faces reports back. Binding it names the history already recorded
under it, retroactively. Names are in no payload a device receives, so an
imported pet arrives as `PetKit pet <id>` — click the name on its card to
change it, which was not possible here before at all.

### A litter box can finally be told about its spray

`dev_k3_device_info` had no route: it fell through to the catch-all, and a T4
asking what its Pura Air is configured as was answered `{}`, forever
(issue #17). The reply now carries what we actually know, in the field set T4
firmware 1.652 parses by name — identity, whatever readings the spray has
reported, and its settings when a real value exists. Every key in that parser is
looked up individually, so an absent one is skipped rather than read as zero;
that is what makes it safe to send only what we have and invent nothing.

`settings.k3Config` used to go out as an empty object against six keys the
firmware reads by name. It now carries them.

`relateT4` is deliberately still absent. Its name and its `%d` admit two
readings — the parent's id, or a 0/1 flag — and the wrong one lands on the
firmware's `diff ID` path.

The reboot half of that issue is not addressed.

### Bluetooth accessories, from @strxno's hardware

- **A write opens the session it needs.** Published on its own,
  `thing/service/ble` is accepted by the parent, forwarded, and does nothing.
  The same 221 frame is acknowledged with a session held open and ignored in
  silence without one, and from here those two look identical.
- **The session is held open, and hung up only on a real reading.**
  `thing/service/connect` carries a `time` field; without it the parent lets the
  radio go before the accessory has said anything worth having. We also hung up
  on ANY reply, including the short 251/252 that precedes a CTW3's run-info
  pass — which is most of why a CTW3 was so hard to get anything out of.
- **A parent is told its accessory list changed.** `dev_ble_device` answers
  `nextTick: 3600` and the parent honours it, so pairing left the device that is
  meant to scan knowing nothing for up to an hour — while the poll pushed
  `connect` for a MAC it had never been told about, which fails looking exactly
  like a wrong scan type. `ble_relay_update` is the trigger, confirmed on a T5.
- **A CTW3 answers cmd 211 over the relay**, though it is silent to a direct
  GATT client on firmware 111. The reply also settles the byte order by
  write-and-read-back: "light off" moved byte 6 and left byte 7 alone.
- **A fountain that is switched off no longer forgets its mode.** A W4, W5, W4X
  or CTW2 reports mode 0 while powered off; that is not a mode, and storing it
  cost the last real one — so switching the fountain back on silently made a
  smart-mode fountain a normal-mode one.

### Provisioning

- The Bluetooth characteristics are found by property when the expected UUIDs
  are not there, and a failure now lists what the device actually exposed
  instead of giving up quietly.
- BLUFI `0x0f` and `0x12` are decoded again, read-only. Neither decides
  anything — the PetKit keys inside custom data drive provisioning — but a
  device that fails at the BLUFI layer says so in one of them, and undecoded
  that arrived as "ignored ESP32 packet subtype 0x12".

### Also

- The patchers work on Axera ARM boards, which keep the writable boot override
  under `/opt` where Ingenic boards use `/system`. Probed rather than decided by
  codename, because D4SH and D4H ship as both.
- The bucket endpoint can be set for a standalone Docker run.

## 1.7.0 — 2026-08-03

### An ESP32 device was being provisioned onto PetKit's cloud

A T4 came up online, visible in PetKit's own app, having never once called this
add-on. The Bluetooth log said it had connected to a server, and it had — just
not to ours.

BLUFI can provision Wi-Fi by itself: set the mode, hand it the SSID and the
password, tell it to connect. This did all of that, and sent PetKit's own
document with the server address alongside as an extra. So the ESP's BLUFI
layer joined the network on its own, the firmware's handler for that document
never ran, and the device carried on with the server list it already had.

PetKit's app sends no native Wi-Fi frames at all — `PetkitBLEManager` has one
outbound call in it — and the SSID and password travel inside the same JSON as
everything else, so the firmware does the joining itself *after* reading where
to phone home. This now does the same. A device that ignores the document will
fail to join, which is loud, rather than join somebody else, which is silent.

### The log-upload guard also stops the device reporting what it recorded

`dev_upload_file_info_v2` is how a device says what it just uploaded: the file
id, the module type, the AES IV, the event it belongs to and the
pet/clean/toilet flags. Proxied, that is a running account of what happened in
somebody's home — every visit, every clip, timestamped — sent to PetKit by a
device its owner has taken off PetKit. The media itself never gets there, which
makes the metadata the whole of what they would learn.

Redaction could not cover it: that rewrites response bodies, and by the time
there is a body the request has been delivered. So it is withheld on the way
out, the same way a log upload naming our own bucket already was. Switching the
guard off proxies it again — it is a guard, not a permanent exemption.

### PetKit's own app, as a source

The provisioning payload and the CTW3 settings block were both settled by
decompiling PetKit's Android app (13.8.1, `com.petkit.android`). Nothing from it
is in this repo — only what the protocol is.

- **`locale` is a time ZONE name, not a language.** The app fills it with
  `TimeZone.getDefault().getID()` — `Europe/Amsterdam`, `America/New_York` —
  right beside the numeric offset, and a captured D4 signup body echoes exactly
  that back. This sent `navigator.language`, so devices were being told their
  zone was called "en-US".
- **The CTW3 settings block is twelve bytes, in the order this already read
  it.** 1.6.0 reordered three of them for the write, following a third-party
  capture, and that was wrong: the app writes lamp switch, brightness,
  do-not-disturb, child lock at bytes 6-9, exactly as the status tail reads.
  Bytes 10 and 11 are two more switches nobody had named — the smart and
  battery inductive sensors — and they are decoded and restated now.
- **Filter reset carries no payload.** The app sends cmd 222 empty; 1.6.1 sent
  a single zero byte.
- **Choosing a flow mode sends power on and pump un-paused**, both fixed at 1.
  1.6.0 derived the pause byte from the mode, which the app does not do.
- **The join report now names what went wrong.** Its ten states come from the
  app's own per-state log lines, including the four failures it had none of:
  a wrong Wi-Fi password used to render as "state 3" and the panel kept polling
  for another twenty-four seconds. State **9 is "connecting to MQTT"** and
  **10 is "online"** — an ESP32 device cannot reach either against this add-on,
  because the TLS bypass it would need has no ESP32 patcher, so it settles on
  the HTTP heartbeat. Stopping at 7 is therefore not a failure.
- The transport split is confirmed to be by model, and it is the same list this
  already calls next-gen: T5, D4SH, D4H, T6, T7, T7 Lite and W7H take PetKit's
  own GATT profile, everything else BLUFI. The JSON document is identical on
  both; only the framing differs.

### Camera feeders had no stream URL, and no patchers either

A D4H or D4SH reports its LAN address in the same free-form string a litter box
does, and the feeder parser was the one that dropped it. Nothing downstream said
so: go2rtc quietly skips a device with no address, and the Patchers tab reports
the whole device as unsupported. Found and fixed by **@nklmilojevic** (PR #12),
confirmed on a D4H.

The extraction now lives in one place for all three parsers — the litter one
knew only the flat key, the MQTT one only the string — and it checks what it
matched. The old pattern accepted `....` as readily as an address, and this
value becomes a go2rtc source and an SSH target.

### A device is told back the timezone it reported

Its signup body carries `timezone` and `locale`, and both were read off the wire
and dropped, so the reply came back with the SERVER's offset and an empty
locale. A device that had just said it was at -4.0 was answered 2.0. The device
is the authority on where it is; a manual override still wins over both.

### The panel can tell you when you are looking at an old copy of it

A 1.6.1 install reported a Bluetooth failure whose log was, word for word, the
output from before the fix — the browser was still running the previous
`app.js`. The server was fine. Nothing anywhere said so, and the only way to
establish it was to compare log strings against the source.

Assets are already versioned by a hash of their content, which defeats a stale
asset. It cannot defeat a stale *document*: `?v=<hash>` only reaches the
browser inside the markup that carries it, so a cached index asks for the old
asset URL and every cache answers it correctly. The index now says `no-cache`
itself instead of getting the header from a match on its path — behind Home
Assistant Ingress the panel is mounted under an opaque prefix, and how that
request arrives was never ours to decide.

And the page now knows which build it is. The stamp travels in the document,
`/api/info` answers the same value live, and a difference between them can only
mean the page is old — so the panel says so, at the top, with a reload button.
The version in **Setup** does not answer this: it comes from the server, so a
fresh server behind a stale page reports the new number while running the old
code.

## 1.6.1 — 2026-08-03

Bluetooth provisioning, from three device reports. The short version: the panel
was writing in one dialect and reading in another, and where a device did
answer, the answer was thrown away.

### Which way a device wants to be written to is now asked

A Purobot Ultra takes a framed envelope — `FA FC FD 46 | type | seq | len |
json | crc16 | FB` — and ignores anything else. A YumShare Solo takes bare JSON
with response, ignores a framed write in silence, and drops the first write
after a connect. The two are mirror images, so no single hardcoded direction
could ever serve both.

The panel now probes with `key 110`, uses whichever framing the device answered
in, and runs the real handshake: credentials, then the device's own join
report, rather than a fixed wait. Contributed by **@nklmilojevic**, verified on
a D4H (fw 867), on top of the protocol **@strxno** reverse-engineered and
verified on a T6 (fw 951). Both models are confirmed working.

Both join states count as joined: the T6 goes `0 → 1 → 6 → 10` and never
reports 7, the D4H stops at 7. Waiting on either alone hangs on half the
models.

### A Pura Max was answering, and was told it had not

A T4 replied three times, the log printed `type 1 subtype 0x13`, and the panel
said the device never answered. `0x13` is BLUFI's **custom data** — the channel
PetKit's own document travels on, the one this sends the credentials over — and
the only replies being read were BLUFI's Wi-Fi report and its error report. The
device was answering in PetKit's protocol, inside BLUFI, and it was discarded.

Custom data is decoded now, reassembled across fragments (BLUFI splits anything
past its chunk size, and a fragment is not JSON on its own), and provisioning
counts as done on either protocol's confirmation.

### Smaller

- A device that accepts the credentials but does not report joining within 25
  seconds says so, with its last known state. It used to return success with
  nothing in the log at all — the one habit 1.5.0 set out to break.
- The join report is logged as it changes, so the log shows progress rather
  than one line at the end.
- Notifications are read from their own offset within the underlying buffer.
  Reading the buffer whole works in Chrome today and is the kind of thing that
  stops working on one platform with nothing to see.
- The credentials now carry `hide`, `ipServers` and the timezone as the
  one-decimal string, matching the only payload confirmed to provision a
  device.
- The provisioning decoders have real tests: the frames from all three reports,
  run through the actual panel code in node. Skipped where node is absent.

### Two feeder details, from a capture of the real cloud

Both from **@cipheredsyntax** (PR #10), taken off PetKit's own servers talking
to a Fresh Element Solo:

- **A feed's id carries its number twice** — `r_20260802_882_882-1` — where
  this sent it once. That shape came from localkit's reimplementation; two
  independent captures agreeing outrank it.
- **A settings write carries no `type` key.** It is inert — the firmware reads
  `payload` and nothing else — but a body shaped like the cloud's is one a
  capture of ours can be compared against.

The rest of that report — a feeder sending its identity in the POST body, and
the heartbeat's `msgType` numbers being wrong — was found independently and
fixed in 1.5.0 and earlier, in both cases more broadly than the report needed:
identity is resolved from the body for every endpoint rather than signup alone,
and the `msgType` values come from the firmware's own three-way branch, read in
two different binaries, rather than being special-cased per family.

### Still true, and worth saying plainly

The bytes this sends an Ingenic device were never the regression. They are
identical in 1.4.0 and 1.6.0 — same document, same chunking, same write. What
1.4.0 did was print "provisioned" without looking at the reply; 1.5.0 started
telling the truth and 1.5.1 fixed the model detection it had broken. This
release is the first that reads what the device says back.

## 1.6.0 — 2026-08-02

### Every Bluetooth write this has ever sent was malformed

The frame that carries a command to a fountain announces its own payload length
in two bytes, low half first. This wrote one. Everything after it was therefore
shifted by one, and the accessory read the first byte of the payload as the
high half of the length: a mode change claimed four bytes and delivered three
and a trailer, and a settings change claimed **780 bytes** and was still being
waited for when the session closed.

Both fail in silence — there is no error, the frame is simply never acted on —
which is why "a settings write cannot be verified" has been in the notes here
since the write path was added. It could not have worked.

Found by comparing this against [aavdberg/ha-petkit](https://github.com/aavdberg/ha-petkit),
which reaches these fountains straight from Home Assistant rather than through
a relay and has therefore had every one of its command layouts exercised on
real hardware. Three sources agree on the eight-byte header, including this
project's own frame *reader*, which has always expected one — so the encoder
and the decoder here were written to two different specifications and nobody
noticed, because nothing ever round-tripped one.

With the length fixed, the mode frame drops the leading zero it used to carry
— that zero was the missing length byte, compensated for in the wrong place —
and becomes byte-identical to the one ha-petkit sends.

### Fountain controls that did the wrong thing when they worked at all

- **Picking a flow mode switched the pump off.** The frame carries power, pause
  and mode together, so it was rebuilt from the last reading — and a CTW3
  reports power 0 in the sleep half of its smart cycle. Choosing a mode now
  states that the pump should run, because that is what choosing a mode means.
- **A mode of 0 was believed.** Same sleep phase, same report: it is not a mode
  and it is not "off", it is the fountain resting between runs. Latched, it
  turned the next touch of the power switch into "off, in no mode". It is
  discarded now and the last real mode stands.
- **Switching a fountain off left it marked as pumping.** The pause byte is
  forced to 0 when the power is.
- **The settings block was written with invented bytes.** Two constants at the
  front were the smart-cycle times one captured frame happened to carry,
  mistaken for structure, and one byte near the end was a value that frame does
  not have. It is rebuilt from the reading now, and the smart-cycle times are
  yours to set.
- **The flow modes are called Normal and Smart**, as PetKit's app calls them
  and as both reference projects do. They were "continuous" and "intermittent"
  — accurate about the pump, matching nothing you can compare against. An
  automation that names the old labels needs updating.

### Where the two projects disagree, the code says so

Three bytes of the CTW3 settings block are read one way here and the other way
by ha-petkit. This reads them from a real status frame, where they are coherent
as light / brightness / do-not-disturb; ha-petkit reads the same positions in a
capture of PetKit's own app writing, where they are do-not-disturb / light /
brightness. Neither observed the other's direction, and nothing says a status
echo is byte-identical to a write.

So the status is decoded the way the status frame reads, the write goes out the
way the write capture reads, and the disagreement is written down where the
bytes are rather than resolved by preference. If a CTW3 owner finds the Light
switch turning do-not-disturb on, that is the note to read.

### Fountains gained what they were already reporting

- **CTW3**: child lock, both smart-cycle times, a module status byte, and a
  power source that says "mains" instead of `2`. An older firmware that sends a
  26-byte status is read rather than dropped — this demanded 30.
- **W4 / W5 / CTW2**: today's pump runtime and both smart-cycle times, and the
  settings frame is decoded at all now, which is where the light, its
  brightness, both schedules and the child lock live.
- **A filter reset** on both families, as a button. It carries nothing built
  from state, so it is the one write that works on an accessory that has never
  reported.
- A status frame too short to be one is dropped whole on the W5 family too. It
  used to emit every field whose offset happened to fit, which turned a
  one-byte acknowledgement into a confident "the pump is on".

### Controls for the W4 / W5 / CTW2 fountains — untested

They had five entities, all read-only. They now have power, mode, light,
brightness, do-not-disturb, child lock, both smart-cycle times and the filter
reset. **Nobody involved owns one.** The layouts come from two independent
sources that agree, and that is all that can be said for them; a settings write
is refused until the fountain has sent a settings frame, rather than guessed
from defaults that would erase both schedules.

`w5_power` became a switch, having been a read-only sensor. If you are running
one, the old `binary_sensor` entity is orphaned and the switch replaces it.

## 1.5.1 — 2026-08-02

### Bluetooth provisioning worked again, on the models 1.5.0 had not broken

1.5.0 taught the Provision tab to recognise BLUFI as well as PetKit's own
protocol, and picked between them by asking the device to list its Bluetooth
services. That list turns out not to be the same thing as what a device hands
over when asked for a service by name: a YumShare Dual-Hopper that opens
PetKit's `0xAAA0` on request does not appear in it, so the tab decided it did
not recognise the feeder and stopped.

Reported by an owner who paired the same device from the hosted provisioning
page minutes later — that page still runs the older code, which asked by name.
Two pages, one device, one difference; without that comparison this would have
read as a broken feeder.

Both services are asked for by name now. The listing survives in one place,
describing a device that answered to neither, where being incomplete costs
nothing.

### Two places pointed at tabs that do not exist

The provisioning log told anyone who selected a Bluetooth-only accessory to
pair it under "Setup", and the capture toggle was described as living under
"Setup → Live settings". Neither exists: accessories pair from **Devices**, on
the panel of the litter box or feeder that relays for them, and the capture
toggle is under **Setup → Settings**.

## 1.5.0 — 2026-08-02

### Some models could never register at all

A Feeder D4 sends its id and serial in the body of its signup request, not in
the header every other model uses. Nothing here looked at the body, so the
device was answered "missing device id" and stopped there — and the endpoint
that hands out MQTT credentials answered **200 with nothing in it**, which is
worse, because there is no error to see. The device simply never appeared.

The body is a third place identity can come from now, after the header and the
query string. This is one report's evidence (thank you), but it is not one
model's bug: about eighteen endpoints resolve a device the same way.

### Bluetooth provisioning on the ESP32 models

The Provision tab spoke one protocol and assumed every PetKit device spoke it.
The ESP32 models do not: a D4 and a T4 carry **BLUFI**, Espressif's own
provisioning profile, and expose nothing at the address the panel was looking
for. Selecting one produced a Bluetooth error about a missing GATT service.

The panel now asks the device which of the two it speaks and uses that one. The
Wi-Fi credentials, the server address and the timezone are the same either way.

Two related things that were wrong for every model:

- **"Provisioned" meant "the write returned".** It was printed whether or not
  the device had understood a word, and the Bluetooth link was cut a second and
  a half later — before a slower reply could arrive. It now means the device
  answered, and says plainly when it did not.
- **The device chooser offered accessories.** A W5, a CTW3 or a Pura Air would
  appear in the list and then fail with a raw error. They have no Wi-Fi to
  configure; the panel says so and points at where they are actually paired.

Feeder Mini and its generation have no Bluetooth setup at all — those still
need a DNS redirect, and the panel names that too instead of failing silently.

### The EverSweet Max Cordless

A CTW3 owner mapped their fountain's whole protocol and sent it in, which is
the only reason any of this exists. It is supported now: tanks, pump, battery,
filter, drinking detection, faults — and its controls, which is the first time
any Bluetooth accessory here could be *set* rather than only read.

Power, working, flow mode, light, brightness, do-not-disturb and both timers.
Two caveats worth knowing: a setting can only be changed once the fountain has
reported at least once, because the device takes its settings as one block and
the rest of it has to be read before one part of it can be written; and the
number the relay is told to scan for is **24** for this model, not the 14 that
1.4.0 guessed.

### A Bluetooth accessory is a device in the panel now

It was three cells in its parent's card: type, address, unpair. Everything the
last two releases added to it — the decoded readings, twenty-one entities, the
controls — existed only in Home Assistant.

It gets its own panel in **Devices**, next to the device that relays for it,
with its state and its controls. Not a copy of a device panel: there are no
HTTP or MQTT counters, no command queue, no patchers. An accessory has no
network of its own, so every one of those numbers would be a zero pretending to
be a reading. What it does have is a **BLE** badge instead of MQTT-or-heartbeat,
a line saying which device relays for it, and — at last — when it last said
anything, which was previously not recorded anywhere at all.

Its controls work from the panel too, not just from Home Assistant, and there
is a **Read now** button: an accessory speaks only when its parent is told to
open a Bluetooth session, which otherwise happens on a timer up to four minutes
away — no way to answer "did that pairing work" except to wait. Where the scan
type is still a guess, the panel now says so on the accessory itself rather
than keeping it in a field nobody reads.

### Accessories were never being asked to report

An accessory only speaks when its parent is told to open a Bluetooth session,
and the only thing that ever told it was the arrival of a status report from
the parent itself. A feeder does not send those. So a fountain relayed by a
feeder was polled zero times, for ever, while looking perfectly paired.

There is a timer now, which is what the real cloud uses. The session is also
closed once the reading is in, instead of being left open indefinitely, and a
Pura Air is no longer asked to open one at all — it is not reachable that way
and never was.

## 1.4.0 — 2026-08-02

### Commands sent over HTTP never arrived

A device that is not on MQTT gets its commands in the answer to its heartbeat
poll. Each one is tagged with a `msgType` telling the firmware what kind of
message it is — and four of the five numbers we used were not numbers the
firmware knows. It logs `error msgType` and discards the message: no reply, no
error, nothing this end can see. The queue drains, the add-on reports the
command delivered, and the device does nothing.

Only "start" was right, by coincidence. **Every settings change, every manual
feed and every connect sent to a device without an MQTT session was thrown
away.** They are the three real values now (0, 1 and 2), read out of two
different models' firmware to be sure it is not one device's quirk.

Two commands answered in the same poll also collided: the device drops a
message whose timestamp is not newer than the last one it ran, so only the
first of a batch was executed. They are spaced now.

This affects every model, not just the fountain.

### The EverSweet Ultra AI had its tanks the wrong way round

The tray and the waste tank were swapped. "Waste Tank Full" was the drinking
tray being full; "Drinking Tray Installed" was the waste tank being seated. An
owner reported this and was told the firmware said otherwise — it does not. The
field is filled by a function the firmware itself calls "get water tray full
state", which is as direct as evidence gets.

Four entities are renamed as a result. **The old ones will stop updating and can
be deleted from Home Assistant:** Waste Tank Full, Waste Tank Installed,
Drinking Tray Installed and Drinking Tray State. What replaces them is Tray
Full, Tray Installed, Waste Tank Installed and Waste Tank State. Transfer Pump
is now Refill Pump, which is what the firmware calls it.

### Flush, Refill and Water Change

The W7H can be told to run its water cycles. It had no buttons at all, because
the values its `start` service takes were unknown; they are now read out of the
firmware, which accepts exactly twenty of them and silently ignores everything
else. Flush and Water Change name themselves in the firmware. Refill is on the
accepted list but not named there, so if one of the three turns out to do
something else, it is that one.

Deep clean is deliberately absent: the cycle exists, but nothing ties it to an
accepted value, and it is the one that needs somebody standing there with a
kettle of boiling water.

### The fountain stops borrowing a litter box's vocabulary

A refill showed up in the timeline as "Odor removal", a flush as "Dumping". The
work-mode names are per device family and the fountain was being read out of
the litter table. It has its own now.

Five more faults are spelled out — clean and waste tank missing, clean tank low,
waste tank full, heater missing — and a fault that arrives as an event reads the
same as the same fault arriving in a status report, instead of showing the
device's abbreviation.

The W7H also gets its Work, Drinking and Error event entities, which are what
automations trigger on. Until now its events were published to entities it had
never announced, so nothing fired.

### Which fountains can actually connect

Only the EverSweet Ultra AI. The EverSweet, EverSweet 3 Pro, Solo 2 and Max
Cordless have no Wi-Fi at all — they pair over Bluetooth to a litter box or a
feeder, which relays for them. They were listed here as network devices because
PetKit's cloud describes them that way, and from the account side a relayed
fountain looks exactly like a connected one.

The add-on knows which ones those are now: a model with no radio that somehow
registers over the network is logged as the anomaly it is, rather than quietly
getting an entity list nothing can fill. The Pura Air spray is marked the same
way. Nothing changes for a fountain you already have paired through a box.

All four can now be paired, not just the W5 — they share one Bluetooth protocol,
so the same entities and the same frame decoding cover them. One number in that
pairing is a guess: what the relay is told to scan for. Only the W5's was read
off a real exchange, and the rest reuse it. If one of them stays silent, there
is a **Scan type** field under Advanced to try another value in; it is the kind
of thing only somebody holding the hardware can settle.

### Under the hood

The W7H is separated from the Bluetooth EverSweets throughout. It shares a
category with them because it is a fountain, but almost none of its protocol:
two tanks, a lift valve, ten hall switches, a camera and an NPU against a pump
and a filter. Every table read out of its firmware is now keyed on that model
alone, so a W4 or W5 can never be answered in a vocabulary describing hardware
it does not have.

## 1.3.0 — 2026-08-01

### The EverSweet Ultra AI can be patched

The MQTT TLS bypass and Local Storage patches now work on the W7H — the first
ARM device. Previously only the Ingenic MIPS models (T5, T6, T7, D4H, D4SH)
could be patched; the W7H showed "no arm variant yet" on every card.

The patchers detect the device's CPU from the binary they download rather than
from a static table, so a device the table has never heard of still gets the
right patch — and one the table has wrong (such as a hypothetical ARM
generation of an existing codename) is refused instead of silently mis-patched.
`DEVICE_CPU_ARCH` and the panel's architecture gate are removed; the binary
itself is the authority now.

ARM patch points were contributed by an external reverse engineer and verified
against the W7H 456 firmware image in the test suite. The MQTT stub is an
8-byte Thumb sequence that clears the TLS verification flags and returns
success, mirroring the 16-byte MIPS stub. The cloud patcher finds isCClassIP
by its unique ITE instruction tail and the five CONNECT_TO guards by the
CURLOPT constant they load, distinguishing them from two structurally similar
sites that must not be touched.

## 1.2.0 — 2026-08-01

### The YumShare Dual-Hopper can be patched again

Applying the MQTT patch to a D4SH failed outright with "Cannot find
mbedtls_x509_crt_verify_with_profile". The symbol was there and was found — the
patcher then threw the answer away, because it checked the first four
instructions against a copy taken from a Purobot Ultra. Those instructions carry
an offset that differs in every binary, so the check could only ever pass on the
one model it was recorded from. It now trusts the symbol, and the fallback for
a binary without one matches the *shape* of a function entry rather than one
build's bytes.

The Local Storage patch had the same fault in a quieter form: it expected an
instruction to be the last one in its function, which is where the compiler put
it on a Purobot and not on a Dual-Hopper. It now looks through the whole
function.

Both are fixed against real firmware rather than reasoning — T5, T6 and D4SH
images are now part of the test suite (`pytest --firmware`), so a patcher that
works on one model and not another fails here instead of on your device.

### The panel says which version is running

New row at the top of **Setup → Connection**. This exists because there was no
way to answer "did the update actually take effect?" — an owner updated, saw
the old entities, and neither of us could tell a stale build from a bug. The
number is now on screen.

### Fountain events

- **Refill done** (`add_water_over`) is a real event. A live EverSweet Ultra AI
  sends it a second after it starts drinking-detection; with no entry for it the
  timeline said `add_water_over (other)`.
- **Work started** was filed as something only litter boxes send. Fountains send
  it too.

### The AI detections moved

Pet, drink and vomit detection now sit on the **AI / Pets** tab beside the
recognition toggle, instead of among Controls with the heater and the flush
cycle. They decide whether a whole class of event is raised at all, which is
what the AI card is about. Vomit detection also gained a description.

Feeders with a camera but no on-device AI (D4H, D4SH) keep their pet-detection
switch where it was — they have no AI card for it to move to.

### Add-ons are called Apps now

Home Assistant renamed them in the interface, so the README, the documentation
and the panel say "app" where they mean the thing you installed. If your menu
still says *Settings → Add-ons*, you are on an older release and everything
works the same; the install steps note both. The word "add-on" survives
everywhere it is still correct — `ha addons`, the Supervisor API, this
repository's own layout.

## 1.1.0 — 2026-08-01

### The EverSweet Ultra AI (W7H) reports what it actually sends

Its entities were borrowed from PetKit's cloud API, which describes a different
generation of fountain. The ones that mattered read unknown forever while the
device was reporting a full mechanism nobody was looking at.

- **New:** waste and clean water tanks, drinking tray, waste lock, heater,
  circulation and transfer pumps, refill, flush and disinfect cycles, the lift
  valve, and the ten hall switches behind them. Plus Last Drink, Last Pet
  Detected and Reboot Reason.
- **Faults are spelled out.** "Tray full" rather than `taryF`.
- **Removed, because this hardware has none of it:** filter level, filter days,
  battery, low battery, replace filter, water lack, pet detected, drink times.
  Also the pause and resume buttons — `power` is not a command this firmware
  answers, so they wrote a field nothing reads and reported success. Delete them
  from Home Assistant if they linger.
- **Drink Times became Last Drink.** The device reports the *time* of the last
  drink, not a count, so the old sensor would have shown a ten-digit number.
- A W7H no longer reports a Device Status of 0. It never sends one, and 0 is a
  real mode — the same defaulting that once had an idle litter box calling
  itself busy.
- New switches for settings its firmware really accepts: drink and vomit
  detection, auto flush, auto water change, the three status lights, the WiFi
  light, and quiet modes for refill and water-level alerts.
- `drink_start` and `pet_discern` are recognised on fountains instead of being
  filed as unknown events, and a detection that recognised nobody is no longer
  recorded as a match on a pet.

### Everything else

- **Provisioning over HTTP said the wrong thing.** On a plain-HTTP page it
  reported that your browser could not provision — on Chrome, where the real
  and fixable problem was the page not being HTTPS. It now says so, the warning
  is coloured like a warning instead of a plain card, and the form is visibly
  switched off while it cannot be used.
- Litter boxes with a camera (T5/T6/T7) gained their six hall switches as
  diagnostics, which is how you tell where a stalled mechanism stopped.

## 1.0.1 — 2026-07-31

- The web panel adds itself to Home Assistant's sidebar on first start. It is
  not something an add-on can declare, and a fresh install hid the panel that is
  its whole interface. Done once — if you take it out of the sidebar, it stays
  out.
- Say that the MQTT broker needs configuring. With the Mosquitto add-on there is
  nothing to do; with any other broker you must set `ha_mqtt_host`, and skipping
  it produced no error at all — the device worked, the panel worked, and Home
  Assistant showed no entities. The add-on now warns.
- **Standalone only:** the device was told to upload its photos and video to
  `https://localhost:9000`, which on the device is the device. The address is
  derived from `api_url` now. Add-on installs were never affected — the
  Supervisor supplies a host address there.

## 1.0.0 — 2026-07-31

Initial release.

What it does, which models are actually verified, and the rough edges worth
knowing before you trust it are in the [README](../README.md) and
[DOCS.md](DOCS.md).
