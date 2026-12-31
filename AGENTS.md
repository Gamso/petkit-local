# petkit-local

A Home Assistant add-on that impersonates the PetKit cloud: a litter box, feeder or fountain
is pointed at it instead of PetKit's servers (the Pura Air purifiers are BLE-only and reach it
through a parent device), and petkit-local answers as the official API, stores events and media
locally, and publishes entities via MQTT discovery.

A device speaks HTTP **or** MQTT, not both: it starts on HTTP and stops polling the heartbeat once
it reaches the broker. Neither transport is dedicated to a kind of message — see `ARCHITECTURE.md`.

It is an add-on **repository** — `repository.yaml` at the root, the add-on in `addon/`, the package
in `addon/petkit_local/`. It also runs as a plain container or bare process (`docker-compose.yml`
at the root, or `--no-ha`); HA Container and HA Core have no add-on system, so that path is
supported, not a fallback.

**Stack.** Python 3.14, one asyncio loop, one container. aiohttp (device API, bucket, panel), amqtt
(embedded device-facing broker), aiomqtt (client for HA's broker), SQLAlchemy 2.0 async + aiosqlite
(`{data_dir}/petkit.db`), Jinja2, ffmpeg. Device identity and settings persist as atomic JSON
(`devices.json`, `ble_devices.json`). `README.md` credits the projects the payloads came from.

## Orientation

`ARCHITECTURE.md` is the map: what each package owns, and how a device request travels through
them. Read it first — this file assumes it.

What a user reads is in `docs/`, one page per subject, and the README only points there.
`addon/DOCS.md` keeps the options and the ports, because Home Assistant shows that file and no
other; its links to `docs/` are absolute for the same reason.

Two rules about placement that the map does not make obvious:

- `devices` depends only on `events` and `utils`. "Which entities does this device publish" is an
  HA question, answered in `ha/categories.py`. Do not answer it from `devices/`.
- `events/codes.py` and `devices/payloads.py` carry almost all the reverse-engineered protocol and
  are deliberately large. Everything below is about not breaking them.

## Invariants — do not break these

- **All protocol knowledge lives in `events/codes.py`** — eight namespaces, each row graded
  (`confirmed`/`inferred`/`unverified`/`conflicted`) and carrying the firmware function behind it.
  Add a code there, not in a private set somewhere: the nine parallel collections this replaced are
  exactly why seven real codes were classified by none of them. `events/decode.py` renders values;
  `events/normalize.py` only does transport.
- **HTTP `event_type` codes are PER DEVICE CATEGORY, not global.** Code `2` is `err_over` on a
  litter box and `feed_over` on a D4H feeder. Always pass `device_type` to `codes.lookup` /
  `classify_event_kind` / `event_label`; omitting it assumes a litter box.
- **Two event-code namespaces, never merged.** Our `dev_event_report` codes are authoritative here;
  the cloud-record API's `LitterRecord.subContent[].eventType` ints overlap on 5/8/10 with
  *different* meanings, so only namespace-independent sub-field decoding (`result`/`start_reason`/
  `err`) is borrowed. NS2 stays quarantined in `codes.CLOUD_RECORD_TYPES`, read by nothing.
- **The capture wins on SHAPE, the firmware RE wins on MEANING.** Where they disagree the row is
  graded `conflicted` and its `note` says how — never pick silently. The repo's original labels
  were neither source: code `8` read "Cleaning started" but is the deodorizing cycle's completion.
- **Days are cut at LOCAL midnight** (`utils/timeutil.local_day_bounds`), and the end of a day is
  midnight-next-day re-localized, never `start + 86400` — DST makes days 23 and 25 hours long.
- **`event_id` is a SESSION key** shared by several distinct reports of one visit; it becomes
  `related_event`, and the dedup key is `event_id + event_type` — deduping on `event_id` alone
  loses every report of a session but the last.
- **`petEvent` alone is not a toilet visit** — only `toiletEvent` means the box was used. Code `20`
  is a pet-appeared episode (`petEvent=1`, `toiletEvent=0`, no weight, no cleaning cycle) that the
  app counts under "Pet", never "Toileting".
- **A state report is a FIXED 29-key dump plus 3 optional keys, and absence is the signal.**
  Measured over 1254 real snapshots across both transports: 29 keys in every single one, and only
  `workState` (166), `lightState` (166) and `refreshState` (32) come and go. Those three are sent
  ONLY while the thing they describe is happening and carry no "off" value — so they must be turned
  into a real 0/1 (`state_parsers.PRESENCE_FLAGS`), because `device.state` is merged into and never
  pruned and a key that stops arriving keeps its last value forever. `refreshState` is also an
  OBJECT, and a non-empty dict is truthy, so a binary sensor bound straight to it latches on at the
  first spray and never returns. Gate any such derivation on `SNAPSHOT_MARKER`: reading absence as
  "off" is exactly as wrong as reading presence as "on" if the payload was never going to carry the
  key. Same rule gives `workState` — a default of 0 there is `WORK_MODES[0] == "cleaning"`, which
  had an idle box reporting itself as cleaning 79% of the time.
- **A litter cycle ends when the box says so, and `events/cycles.py` is the one place that decides.**
  It is kept on `Device.litter_cycle` (persisted: only the start event says when a maintenance began)
  from the events and from the work state of the message being read, never from `device.state`. A T4
  goes on sending the finished dump's `work_state`, so after an end that mode opens nothing until an
  idle report. A dump's second pause has the first one's `event_id + event_type`, so `is_new` is False
  for it: steps are applied regardless, starts and ends are not. `started_at` is the server's receipt
  (that T4's clock was 3508 s off; its own times are used for their difference only) and stays None
  for a start nobody saw. No timeout may end maintenance.
- **Every MQTT `params` carries the transport envelope with the telemetry** — `XDevice`, `event_id`,
  `timestamp`, `content`, `state` (`ingest.MQTT_ENVELOPE_KEYS`). `XDevice` is the signed request
  credential. Strip it with `telemetry_only()` before anything merges `params` into `device.state`,
  which the panel renders verbatim.
- **`CLOUD_STORAGE` and `CLOUD_DOUBLE` cover the same timespan and must never be joined** — hence
  the stitch episode key `(device_id, related_event, category)`. A stitch deletes its sources, so
  the joined output is verified before anything is removed (`media/stitch.py`).
- **moduleType -> role -> capability**; roles share capabilities, so never assume role == capability
  (`_MODULE_TYPE_TO_CATEGORY` / `CATEGORY_TO_CAPABILITY`, `events/normalize.py`):

  | moduleType | role | capability | folder |
  |---|---|---|---|
  | `CLOUD_STORAGE` | fullVideo | fullVideo | Playback — main stream, ~4s chunks |
  | `CLOUD_DOUBLE` | cloudDouble | fullVideo | Timelapse — ~4x, silent, low-res |
  | `EVENT_VIDEO` | dynamicVideo | dynamicVideo | Clips — the app's "Highlight" |
  | `EVENT_PREVIEW` | eventImage | eventImage | Snapshots — one poster per event |
  | `SHIT_PICTURE` | wasteCheck | eventImage | Waste — the "check waste" gallery |
  | `HEALTH_PRED` | healthPic | eventImage | Health — stool analysis |

- **A K3 is in three payloads and in none of them is it a relay entry.** It is excluded from
  `dev_ble_device` on purpose — listing it there makes the parent treat it as a second, unpaired
  device. Its binding is `dev_device_info`'s `k3Device`, its parameters are `settings.k3Config`
  (six keys, each named in T4 `_pk_WAN_parse_item_k3_info`), and its own detail is
  `dev_k3_device_info`. That parser looks every key up individually, so an absent one is skipped
  rather than read as zero — which is what makes it safe to send only what we know. `relateT4`
  stays out until somebody reads the branch consuming it: parent id and 0/1 flag are both
  plausible, and the wrong one lands on the firmware's `diff ID` path.
- **We ask PetKit only when a button is pressed, and we sign as the device to do it.** The account
  holds things nothing else does — an accessory's pairing `secret`, a pet's reference photos — and
  `http/cloud_fetch.py` asks for them directly rather than waiting to overhear a proxied reply. The
  `X-Device` signature is T4 firmware 1.652's own two format strings, `id%snonce%stimestamp%utype%s%s`
  hashed and `id=%s&nonce=%s&timestamp=%u&type=%s&sign=%s` sent; PetKit answers `704` to anything
  else. Two inputs must come from the device, never from us: `signing_secret` (ours is accepted only
  by us) and `Device.wire_type`, the `type` spelling the firmware itself uses — it is hashed, so
  `T5` and `t5` are different requests. It is recorded from live traffic and persisted, because a
  restart that lost it would sign the next fetch with our lowercase codename and be refused.
  **This must never become a poller**: nothing in the add-on may reach PetKit on a schedule of its
  own, or without a button or a device request. The ONE exception is proxy mode's opt-in keep-online
  heartbeat (`http/presence.py`, panel switch `proxy_keep_online`, off by default): a device on
  local MQTT stops sending its HTTP heartbeat, PetKit's app then calls it offline, so its last
  recorded heartbeat is sent for it, signed the same way — but only from
  `mqtt/auth.py::on_mqtt_packet_received`, i.e. paced by that device's own packets (PINGREQ
  included), at most once per `MIN_INTERVAL_SECONDS`, gated on proxy mode, a live local MQTT
  session and an adopted real `api_secret`. PetKit's reply is recorded and never applied: no
  command, setting or address from it reaches the device. Nothing may be added beside it. Proxy
  mode's face photos are inside the rule, not beside it: `ai/cloud_faces.py` fetches one only within
  a device's own proxied `dev_discern_pic` or its GET of the `/faces/cloud_*` URL that reply was
  rewritten to — the request it would otherwise send PetKit's storage itself. A pet imports under a NEW local id with PetKit's id bound as a `device_pet_ids_json` alias,
  because that foreign id is what a box matching against cloud-cached faces actually reports
  (`resolve_pet_ref`); `bind_pet_ref` then names the history retroactively.
- **The owner's PetKit account answers one question, on one button.** `http/cloud_account.py` holds
  it (panel only, never an add-on option, never the app API) for `ctw3/upgradeCheck`, which PetKit
  refuses to a device's signature and to nobody signed in (code 5). PetKit keeps one session per
  account, so signing in can sign the owner out of PetKit's app: sign in only when a check needs it,
  reuse the stored session, never on a schedule. What is stored (the password's MD5, the session) is
  enough to sign in: never return it, never log it. It goes only to `GATEWAY_DOMAINS`, over verified
  TLS, whatever server PetKit's list names. Do not add a second use without asking the owner.
- **A CTW3 is read by ONE Bluetooth at a time, and the answer to its 69 erases its history.**
  With `BLEDevice.direct` on, the server reads it (`ble_direct.py`) and `ble-sync` gives the phone no
  secret, so it asks `/sync` instead of connecting. `session.py` answers a 69 only for a history longer
  than one chunk (`codes.CTW3_HISTORY_CHUNK_BYTES`), and only after the records are in the store.
  Turning the switch on is the press that may ask PetKit for the pairing secret; the reading loop
  never does.
- **An ESP32 is offered firmware only while a job armed in the panel says so.** `dev_ota_check`
  answers "no update" otherwise, exactly as before (`http/handlers/ota.py`), and the only firmware
  it ever names is a release stored by `patchers/esp32_ota.py`: PetKit's own image fetched on a
  button press, MD5- and integrity-checked, kept verbatim for rollback, and the same image with one
  certificate swapped. A job is ONE pass. The other app partition keeps the image the device ran
  before, and the bootloader falls back to it only if ours fails verification — the D4 1.267 and
  T4 1.652 apps have no app rollback (`ESP_OTA_IMG_PENDING_VERIFY` handling is compiled out), so
  nothing else switches back. A second pass would overwrite that safety net. Proxy mode must not
  forward an armed offer (`offers_firmware`): redaction turns every OTA reply into "no update".
  A job reaches the device over HTTP only (heartbeat nudge, `dev_ota_check` offer), and a patched
  device on MQTT no longer polls the heartbeat. So while a job is armed the broker refuses that
  device's CONNECT (`esp32_ota.held_on_http`), and arming closes the session it already has
  (`mqtt/broker.drop_device_session`). Handing it the placeholder key is not enough: a device on
  MQTT does not ask for credentials again until it boots.
- **Every patched ESP32 is handed ONE shared broker name, and the broker answers to it by SNI.**
  The firmware builds `<pk>.iot-as-mqtt.<region>.aliyuncs.com` itself — the domain is a fixed
  table entry, the key is prepended at runtime, so no image patch can drop it — which is why the
  KEY is what is shared: `payloads.PATCHED_PRODUCT_KEY` (`petkit-local-mqtt`), one DNS record for
  every patched device. `esp32_ota.uses_local_broker` is true once a job flashed it `patched` and
  no job is armed, and `esp32_ota.handed_broker` is the one decision for BOTH credential paths
  (`dev_iot_device_info` and proxy mode's rewrite): the shared key then, `petkit-local-http`
  for an unpatched one (or one mid-job). Identity survives the sharing because the device name
  is unique: `by_mqtt_name` resolves the shared key by name, and `mqtt/auth.py` adopts the key a
  device connected with as its `mqtt_product_key`, because every topic sent to it is built from
  that field. The broker shows that device the leaf the ESP32 CA signed, chosen by the SNI name it
  sent (`mqtt/broker.Esp32Certificate`, gated on `BROKER_NAME_RE`); every other device keeps the
  self-signed `broker.crt` the Linux `cacert` patcher trusts. The SNI callback never raises — a
  failure there just serves the default cert, which is the pre-feature behaviour. One wildcard leaf
  covers every product key (a device patched before the shared key dials its own until it next
  fetches credentials), re-issued if the CA was re-minted.
- **Never 404 a device.** Unhandled endpoints fall through to `handle_catchall`; firmware reads 4xx
  as a server fault and retries forever. The `/{path:.*}` route stays registered last. Proxy mode
  holds the same line from the far side: an upstream that is unreachable, slow, or that REFUSES
  (a device the real cloud never heard of gets 401 on everything) falls back to the local answer.
- **Proxy mode never hands a device an upstream credential, server address or firmware.** Redaction
  is content-keyed, not endpoint-keyed (`http/redact/`), so a hostile field is caught on an
  endpoint nobody expected it on. Only *blocked* rules are persisted — the address, MQTT, STS and
  timezone rewrites fire on routine polling, so recording each one would bury the attempts that
  matter. Proxy mode and capture are configured ONLY from the panel; no add-on option, no CLI flag.
  The one proxy setting the app API also writes is `proxy_pets_source` (whose pets a camera
  recognises), through the same live dict and overrides file — never whether the cloud is reached.
- **Proxy mode LEARNS settings, it never changes what is relayed.** A device that reports no
  settings of its own (a W7H) is only ever told them by the cloud, so `ha/learn.py` records the
  fields of a relayed `thing.service.property.set` (`mqtt/upstream.py`) and of a served proxied
  `dev_device_info` `settings` block (`http/middleware/proxy.py`) exactly as an HA write would, from
  the REDACTED body (MQTT: after the frame is published; HTTP: before the reply is returned, which
  it never changes). Allow-listed to `settings.` fields the device's own entities read plus the
  `*MultiRange` windows `schedule_targets` offers; `timezone` is never learned
  (`Device.timezone_offset` has its own precedence). A `property.set` overwrites; a
  `dev_device_info` only fills fields never stored, because the account still holds the old value
  of anything set from HA while proxied. Applies to every model; only the W7H depends on it.
  Nothing is learned with proxy mode off.
  The same reply's `typeCode` is the device's GENERATION (2 = Pura Max 2, Dual-Hopper 2;
  `utils/const.py::MODEL_GENERATIONS`, graded) and is learned too (`learn_generation`); it only
  names the device and is never served back. The owner's Model choice in the panel always wins.
  A Bluetooth accessory has a generation too (a CTW3 is an EverSweet Max Cordless or Max 2,
  `BLEDevice.generation`, same precedence), but NOTHING learns it: the relay list's `type: 24`
  is the scan number for every CTW3, and no frame is known to carry it. Do not invent a source.
  A cloud `user/get` push and a proxied `dev_multi_config` are NOT learned from yet: neither shape
  has been captured for this purpose.
- **A heartbeat delivering a command is never forwarded in proxy mode.** `pop_commands` is
  destructive and at-most-once and has already run by the time forwarding could start, so ANY await
  between the pop and the send can lose the command — and `wait_for_heartbeat`, which watches the
  queue drain, then reports it delivered. `handlers/heartbeat.py::carries_commands` is the gate.
- **A device on MQTT STOPS polling the HTTP heartbeat.** Confirmed on a T5: it went quiet over HTTP
  ~40s after its CONNECT and stayed quiet for as long as the session lived. So liveness may never be
  judged on HTTP timestamps alone — `mqtt/auth.py::on_mqtt_packet_received` stamps `last_mqtt` from
  every packet the broker reads, PINGREQ included, and `device_is_stale` counts it. Get this wrong
  and the watchdog calls the healthiest device offline, clears `mqtt_connected`, and routes its
  commands to a queue the device is no longer polling — the failure that needed an add-on restart.
- **`mqtt_connected` picks the transport and the transport has no delivery report.** Publishing to a
  topic with no subscriber raises nothing, so a stale True does not fail — it swallows commands. It
  goes up only on an authenticated CONNECT and comes down three ways:
  `on_broker_client_disconnected` (immediate), the heartbeat's `?iotStatus=0` (backstop for a
  session that ends without the broker noticing), and the offline watchdog (last resort).
- **A reconnect can be an MQTT take-over, and the newest connection wins.** A T5's client id
  carries the real `timestamp=`, so a returning T5 is a NEW client. A patched ESP32's does not: its
  SDK (`_v=sdk-c-3.2.0`) sends a fixed `timestamp=2524608000000`, so a box that reconnects before
  the broker noticed it leave reuses the id of a connection that is still open (#106). Stock amqtt
  ended BOTH: on a resumed (`clean_session=0`) session it hands the new connection the old
  `Session` OBJECT, then the old connection's teardown marks that shared session `disconnected`
  (broadcasts skip it), fires `CLIENT_DISCONNECTED` with it (so comparing `Session` objects cannot
  tell it from a real loss), and the session monitor reaps it a second later with the new handler
  inside. `mqtt/broker.py::DeviceBroker` fixes it at the source: once the new CONNECT has
  AUTHENTICATED, the connection it replaces is closed and its teardown stops only its own handler —
  no state change, no will, no `CLIENT_DISCONNECTED`. A clean CONNECT gets a fresh `Session`, so
  there the disconnect hook's object comparison still matters, and the replaced connection, which
  amqtt would leave open and deaf, is closed too. A refused CONNECT takes the device off MQTT: the
  open connection is closed with an ordinary teardown.
  **A device never resumes a session** (#150): `DeviceBroker` reads every device CONNECT as
  clean_session=1, so a take-over gets a fresh `Session` and a CONNACK with session-present 0.
  The T4 asks to resume (clean_session=0) and, answered session-present=1, stopped receiving
  what we published while its own frames still arrived. The broker delivered fine in every
  test, so the cause is a HYPOTHESIS about the firmware, still to be confirmed on hardware.
  QoS 0 everywhere and `_server_subscribe` on every CONNECT mean no session state is worth
  keeping. Our bridge and other non-device clients keep amqtt's handling.
  **Re-check it on EVERY amqtt version change** (a Dependabot bump included): `DeviceBroker`
  overrides four PRIVATE methods written against amqtt 0.12.2 — `_initialize_client_session`,
  `_delete_session`, `_authenticate` and `_handle_disconnect` — wraps
  `BrokerProtocolHandler.init_from_connect`, replaces `stream_connected` (the packet size
  cap, `CappedReader`), and reads `_sessions`, `_stop_handler` and the
  take-over loop in `_handle_client_session`. Diff those in the new release, and run
  `tests/test_mqtt_takeover.py`, which drives the real broker. The requirement is left at `<1`
  on purpose, so this check is the guard. Once amqtt fixes the take-over upstream, delete
  `DeviceBroker` rather than keep it in step.
- **A T5 sends no SUBSCRIBE — the broker subscribes it, or it receives nothing.** Confirmed on
  hardware: a session that authenticated, PINGREQ'd and posted telemetry for minutes held an empty
  subscription list, so every `thing/service/*` publish — ours and every one proxy mode relayed
  down from the real cloud — was accepted by the broker and dropped. `mqtt/auth.py::_server_subscribe`
  adds `topics.downstream_filters` on `CLIENT_CONNECTED`, at QoS 0 (what we publish; a higher value
  could deliver a QoS-1 message this firmware may never ack). The OTA topic is deliberately NOT among
  them. `Device.mqtt_subscriptions` makes it visible, because a publish to a filter nobody holds
  looks exactly like one that was obeyed.
- **A `_reply` travels the opposite way to the topic it answers.** The device acknowledges a
  `thing/service/{name}` on `thing/service/{name}_reply`, so `topics.is_server_published` must not
  claim it — classifying it as ours dropped the only evidence a command ever arrived. (Our own
  `thing/event/{t}/post_reply` never reaches that check: `EVENT_PATTERN` anchors on `/post`.)
- **Entity keys are user state** — renaming an `EntityDef` orphans live entities. HA's silent-
  rejection rules (select labels, `text` max 255, `| default(...)`, `'None'`) are in `ha/discovery.py`.
- **The app API (`app_api/`, port 8097) is the one surface built for the internet, so it stays
  apart.** It is its own application serving `/app/v1` only: no panel or device route is ever
  mounted on it, and it is mounted on neither of theirs. A route needs a bearer session unless its
  handler is marked `@public` or `@credentials`, so a new route is authenticated by default; with
  no password set, everything answers 401. Admin features (patchers, firmware, capture, proxy,
  BLE) never appear there. Its JSON is built field by field in `serializers.py` — never a panel
  dict — and `openapi.yaml` must list exactly `server.ROUTES` and exactly those keys (tests check
  both). Only hashes of the password (scrypt) and of session tokens are stored, never in add-on
  options; the panel is the reset path and must therefore never be exposed the same way.
- **Device input never raises.** Untrusted scalars go through `utils/coerce`, untrusted path
  components through `utils/paths.safe_join` — `http/bucket.py` listens unauthenticated on 0.0.0.0.

## Dev commands

```sh
cd addon && pytest                   # the whole suite, no device or broker needed
cd addon && pytest --firmware        # also the patcher tests, if tests/firmware/ is populated
ruff check petkit_local/ tests/      # narrow lint gate; CI runs it too
# The panel's CSS/JS are prettier-formatted (.prettierrc at the repo root).
# CI checks this, so run it before pushing rather than after:
npx prettier@3 --write addon/petkit_local/web/static/js/*.js addon/petkit_local/web/static/styles.css
pytest tests/test_media_stitch.py    # one module
# deploy to a HAOS box — code/Dockerfile only. If config.yaml itself changed, the Supervisor
# caches it by mtime: rsync, `touch` it, `ha supervisor restart`, `ha addons update <addon>`.
rsync -av --delete --exclude='__pycache__' --exclude='*.pyc' \
  addon/ root@<HAOS-HOST>:/addons/petkitlocal/
ssh root@<HAOS-HOST> 'chown -R root:root /addons/petkitlocal && ha addons rebuild local_petkitlocal'
```

**NEVER deploy an untested Dockerfile.** The Supervisor deletes the old image before rebuilding, so
a build that fails leaves NO image: the add-on drops to `state: error` and the devices lose their
local cloud until it is fixed. Build it first with plain `docker build` in `/tmp` on the box, then
rsync. Recovery is restore-known-good, `ha addons rebuild`, then `ha addons start` — rebuild alone
does not restart it.

**`build.yaml` is dead** (removed in Supervisor 2026.04.0) and so is `ARG BUILD_FROM`: the Supervisor
substitutes its own base image, one with no Python, and the build dies with `pip: not found`. The
Dockerfile is the single source of truth now — hardcode `FROM`, and key anything per-arch on
BuildKit's own `TARGETARCH` (which is what the 32-bit-ARM glibc base does).

## Known limitations / unverified

- **MQTT-side, a real T5 has now connected — the transport is confirmed, the semantics are not.**
  Settled on hardware: TLS CONNECT with the `mqtt` patcher applied, `keep_alive=62s`, and an
  HMAC-SHA256 signature that matches ours exactly except that the device sends it in UPPERCASE hex
  (compared case-sensitively it fails every CONNECT, invisibly, until `mqtt_strict_auth` locks the
  device out). `property` events arrive and round-trip. Still unconfirmed: the semantic event types
  (`pet_in`, `clean_over`, …) `mqtt/bridge.py` and `ingest.from_mqtt` dispatch on — a wrong guess
  degrades to `event_kind="other"`. The device offers only RSA and PSK cipher suites, so the broker
  sets `DEFAULT:@SECLEVEL=0` (`mqtt/broker.py`) — Python 3.12's default context drops plain RSA and
  the handshake finds no shared cipher.
- **`mqtt/upstream.py` has now reached the real Aliyun broker, and its TLS is NOT authenticated.**
  The CONNECT is accepted, which confirms port 8883, `securemode=2`, the client-id shape and
  `build_credentials` at once. The endpoint chains to `CN=Aliyun IoT Root CA`, a private root in no
  public store, never sent, with no AIA to fetch it from — so the default context failed every
  connection with CERTIFICATE_VERIFY_FAILED. `build_tls_context` therefore encrypts without
  verifying. The device is in the same position (`/app/bin/ctrl` embeds only GlobalSign Root CA,
  which does not validate this chain, and the T5 rootfs holds no copy of the Aliyun root), so this
  matches the firmware rather than relaxing something it enforces — but anything on the path can
  pose as the cloud and have its commands relayed down. OTA stays blocked and redaction still
  applies, neither resting on server identity.
- **SOME settings writes ARE observable in telemetry** — `property/post` carries more than sensors.
  A T5 answered a `property.set{timezone}` with a `property/post` carrying the new value ~30s later
  (verified on hardware 2026-08-12), and the 2026-08-11 four-family capture shows the same frame
  carrying `locale`, `sandType`, `cameraPosition`, `wtLock`, `sprayResetTime` and the whole
  `package*` block. Which fields come back is per family and largely unmapped, so a write that
  produces no echo is not proof it failed. In proxy mode `dev_device_info` is answered by the real
  cloud rather than the device, so that route confirms nothing either way. Note the raw
  `{"suffix","payload"}` panel escape hatch publishes VERBATIM: a command sent that way lacks the
  `method`/`id`/`params` envelope and the firmware has nothing to dispatch on. Use the `entity`
  form, which builds it (`ha/commands.py`).
- **State parsing** is confirmed against real T4/T5 captures; spellings for other codenames come
  from pypetkitapi and localkit. Capture mode (panel: Maintenance -> Live traffic) collects
  what is needed to fix one.
- **Protocol soft spots** (all graded in `events/codes.py`, all visible in the panel's Debug info):
  codes `4`/`13` have no firmware name and are labelled from their work mode; the `key` field the
  RE gives `8`/`17` appears in none of our 68 captures. (`17` is settled: it is the LED
  illuminator, once per recorded episode -- see its note in `events/codes.py`.) `highLight` has no
  observed `moduleType`.
- **The AI chain is settled, and its two `score`s are not the same number.** `dev_discern_config`'s
  `score` (25) is the BODY-DETECTION floor deciding whether an episode opens at all;
  `content.score_info[].score` is a face-match similarity running to 1846. Never compare them —
  that confusion is how the endpoint was misread for a year. `area` (6000) IS a floor on the
  detected bounding box in detector pixels, and both values persist to device flash
  (`user.conf` `other.minArea`). Confirmed in `ctrl`: `get_pet_discern_config_by_network`,
  `get_update_face_score_info`.
- **`score_info[].id` is the pet id we handed out**, copied verbatim from `dev_discern_pic`'s outer
  `list[].id`. It lands in `events.pet_ref`; only `PetRegistry.resolve_pet_ref` promotes it to
  `pet_id`, because a box still holding faces cached from PetKit's cloud reports THAT cloud's id.
  Writing an unresolved ref into `pet_id` fabricates an HA pet device for a row that does not exist.
- **`discernPic` in the state report is a readback**, not a config echo: the `discern[].id` values
  the device downloaded and feature-extracted (features persist in `/system/feature.bin` there). It
  is the only proof a `dev_discern_pic` payload was accepted, and the first thing to check when
  recognition does not work.
- **Camera `still_image_url`** needs the device IP from a state report plus a rooted Ingenic device
  running `tserver`. **Video thumbnails need ffmpeg**; image thumbnails are the original file.
- **The device has no timezone of its own, and there are TWO ways to give it one.** BLE
  provisioning (`ssid:%s pwd:%s hide:%d locale:%s timezone:%f`) is the path that survives being
  the only one used, so a device provisioned before that field was sent burns UTC into video
  watermarks. But `property.set{timezone}` also works at runtime, and the value **must be a JSON
  STRING**: `parse_recv_property_set_normal` reads `cJSON.valuestring` and calls `atof()`, so a
  JSON number leaves `valuestring` NULL and the write is a silent no-op. Verified on a live T5
  (2026-08-12): the number changed nothing for minutes; `"5.75"` moved the video watermark within
  ~30s. The handler is present in T5 and D4SH (MIPS) and W7-262863 (ARM), where `timezone` is the
  only field in a whole run of `===== set X (%d) =====` handlers read as `%s`. Readback is LOSSY —
  the device reports its own `%.1f`, so `5.75` comes back as `5.8`. HTTP `dev_device_info` still
  wants a NUMBER for the same field.
- **K2/K3 entity definitions assume a WiFi purifier** that does not exist — both models are
  BLE-only today.
