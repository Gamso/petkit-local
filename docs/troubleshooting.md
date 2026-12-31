# Troubleshooting

- **No entities appear in Home Assistant:** confirm the device reached it (the log
  shows `Signup` / `State report`), and that the MQTT integration is configured.
- **Controls show "unknown":** they render from device settings; they populate
  from defaults immediately and update on the first change.
- **Device shows unavailable:** it hasn't reported within `offline_timeout`.
- **Device connects but then does nothing:** power-cycle it before investigating
  anything else. The firmware can abort its own start-up sequence part-way and
  carry on looking healthy — the process stays alive and the MQTT session
  authenticates normally, so from this side it is indistinguishable from a
  device that simply has nothing to say. Seen on a T5 and on a W7H; a reboot
  fixed both. If it comes back, the device's own `devRun.log` in **Device logs**
  names the file and line that handled each response, which is how the T5's
  cause was found.
- **Wrong sensor values:** the state parser is tuned from limited samples — turn
  on [the capture](proxy-mode.md#recording-the-traffic) and open an issue with the
  collected `*.jsonl` — but read the warning there first.

## T4 litter-level calibration

On the Pura Max (T4), leveling the litter and confirming that it is full are
separate operations. If the device still reports low litter after a refill:

1. Fill to the **MAX** line, with no cat inside.
2. Double-press **OK** on the device and wait for leveling to finish.
3. Press **Finish Litter Calibration** in the panel, or the matching Home
   Assistant button. Confirm the panel's reminder only after completing the
   first two steps.

The button is available only for T4 and refuses offline, busy, occupied or
unknown device state. It confirms the current fill as the new full baseline;
it is not a way to silence a low-litter warning without adding litter.
Queued delivery is not calibration success: the displayed percentage changes
only when the device reports it. The command and HTTP completion were verified
on two stock T4 devices running firmware 1.652. Other models keep their
existing command meanings.

## Getting help

- **Maintenance → Live traffic** shows every request a device makes. It can also [record
  them to files](proxy-mode.md#recording-the-traffic), the single most useful thing to
  attach to an issue — once you have read what such a file gives away.
- The **Settings** page has connection diagnostics and the exact values a device
  needs.
- [Open an issue](https://github.com/Gamso/petkit-local/issues). For a security problem,
  follow [SECURITY.md](../SECURITY.md) instead.
