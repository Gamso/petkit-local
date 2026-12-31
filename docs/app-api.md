# The app API

For whoever writes a client. Setting the API up, its password and its sessions are in
[The phone app](phone-app.md).

The API is described by an OpenAPI 3.1 file served at
`/app/v1/openapi.yaml` (public once a password is set), which a Kotlin client
can be generated from. Media URLs in responses are paths; fetch them with the
same `Authorization: Bearer` header as everything else — there are no signed
URLs to leak into logs. Adding a field is a compatible change; anything else
moves to `/app/v2`.

Live updates come over one WebSocket, `/app/v1/ws` (not to be confused with
[live video](#live-video)). Its messages are in the same file (`UpdateMessage` and the
`Update*` schemas): a `hello` with every device as `DeviceDetail`, then `state`
(only the entities that changed), `device` (a summary, when it went online or
offline, or when a litter box's cycle moved on),
`device_removed` and `timeline` (a card to insert or replace by `id`, with the
ids it `replaces`). Open the socket before fetching the timeline and merge by
`id`. It closes with `4401` when the session ends (sign in again), `1013` when
the app read too slowly (reconnect) and `1001` on shutdown — the same codes as
the live-video socket, so one handler covers both. Writes answer
`delivered`: `mqtt`, `queued` or `local`.

A litter box's `cycle` is what it is doing now, null when idle: `mode` (the
words of the Device Status sensor, `maintenance` included), `phase` (`active`,
`paused`, `resetting`), `pause_reason`, `started_at` and
`typical_duration_sec`. `last_cycle` is how the previous one ended. The box
reports no progress, so show the time left as an estimate, and only when both
`started_at` and `typical_duration_sec` are there: the first is null when the
server was started in the middle of the cycle, the second until one has been
seen whole. `started_at` is on the server's clock, which `hello` gives as
`server_time`. Wait for `cycle` to go null rather than for the estimate to run
out, and for maintenance rather than for your own `maintenance_stop`: the box
can leave it from its own buttons, and takes a while to put itself back.

Bluetooth accessories are listed by `/devices`, `/devices/{id}` and the socket
like any device, under their own id: `connection` is `ble`, `parent_id` names
the device relaying them, and that device's `accessories` lists each as
`{id, type, kind}` (a `purifier` there is a K3). Their actions and settings use
the same routes and answer `409 accessory_unreachable` when the parent is not on
MQTT; the feeding and live-video routes answer 404 for them.

## Live video

The full message flow and close codes are in the OpenAPI file.

- **HLS with Media3/ExoPlayer** is the shortest path: an `HlsMediaSource` on
  `playlist.m3u8`, with the bearer header set once through
  `DefaultHttpDataSource.Factory().setDefaultRequestProperties(...)`, which
  every playlist and segment request then carries. Every URI in the playlists
  is relative to that route.
- **The WebSocket** needs the bearer header on its upgrade request, and a
  browser's `WebSocket` cannot send one — so go2rtc's `video-stream.js`, which
  opens its own socket, cannot be pointed at it as is. In a WebView (Android's
  supports Media Source Extensions), open the socket natively with OkHttp,
  which can send the header, and hand each message to the page — through a
  `WebMessagePort` (androidx.webkit, array-buffer messages) — where a short MSE
  script creates a `SourceBuffer` with the type from the first text message
  and appends every binary one in order (the MSE half of go2rtc's
  `video-rtc.js` is a model). Natively, a Media3 `DataSource` fed from the same
  OkHttp socket can play the stream as fragmented MP4, with no WebView, for
  more work.
- On close code `1013` (the phone did not keep up) switch to HLS; on `4401`
  sign in again; on `1011` or an `error` message retry after a few seconds.

## Talking through a camera

`/app/v1/devices/{id}/talk` is a WebSocket (bearer header
on the upgrade). Wait for `{"type":"ready"}`, then send the microphone as
binary frames of raw PCM — signed 16-bit little-endian, 16 kHz, mono, exactly
what `AudioRecord` records with `ENCODING_PCM_16BIT` and `CHANNEL_IN_MONO` —
and end with `{"type":"stop"}`. Each device's `talk` field says whether to
offer the button at all (`available`, `needs_patcher`, `device_unreachable`,
`unsupported`), and anything that goes wrong is an `error` message with a
`code`; both are listed in the OpenAPI file.

## Pushed notifications

`PUT /app/v1/push` `{endpoint, kinds?}` registers (or
replaces) the calling session's endpoint and `DELETE /app/v1/push` removes it;
`session.push` in `/app/v1/info` says whether one is registered. The message is
the `PushMessage` schema of the OpenAPI file — every key and every `code` is
listed there. `kinds` are the session's own, shared with the [notification
socket](#notifications-over-a-socket); left out of `PUT /app/v1/push`, they stay as they were.

## Notifications over a socket

`GET /app/v1/notifications/ws?after=<id>` is the socket
(bearer token on the upgrade). It sends a `hello` (with `last_id`, how many
notifications are `replayed`, and whether there was a `gap`), then each
notification as `{"type":"notification","id":42,"replay":false,"message":{…}}`,
where `message` is the same `PushMessage` a pushed endpoint receives. Pass the
highest `id` received as `after` when reconnecting; leave it out the very first
time. One socket per session: opening a second closes the first with `4409`.
It closes with `4401` when the session ends (sign in again, do not retry),
`1013` if the app read too slowly (reconnect with `after`; nothing is lost) and
`1001` on shutdown. `GET`/`PUT /app/v1/notifications` `{kinds}` read and set the
kinds this phone receives, with no push endpoint needed, and list which kinds
the panel has switched on. Every message and parameter is in the OpenAPI file
(`NotificationSocketMessage`, `NotificationSettings`).
