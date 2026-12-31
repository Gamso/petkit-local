# Install

petkit-local runs in three ways, with the same features in each. Once it is up,
[connect a device](connect-a-device.md).

| You have | Use |
|---|---|
| Home Assistant OS or Supervised | [the Home Assistant app](#home-assistant-app) |
| Home Assistant Container or Core, or no Home Assistant | [Docker](#docker) |
| a development machine | [the source](#from-source) |

## Home Assistant app

**Settings → Apps → Install app → ⋮ → Repositories**, add:

```
https://github.com/Gamso/petkit-local
```

> Recent Home Assistant releases renamed **Add-ons** to **Apps** in the interface. If your menu still
> says *Settings → Add-ons → Add-on Store*, you are on an older version — the same ⋮ → Repositories
> step is there. Everything under the hood is still called an add-on, so `ha addons`, the Supervisor
> API and this repository's own layout keep that word.

Install **PetKit Local**, then open its **Configuration** tab before starting it:

- **If you run the Mosquitto app**, there is nothing to fill in — the Supervisor hands over the
  broker and its credentials.
- **If your broker is anywhere else**, set `ha_mqtt_host` (and `ha_mqtt_user` / `ha_mqtt_pass` if it
  wants them). Leave it empty and everything still works except the part you probably came for:
  nothing is published to Home Assistant, so no entities appear.

`api_url` can stay empty — it asks the Supervisor for your host's LAN IP. Now start it and open the
panel from the sidebar. Every option, the ports and troubleshooting are in
[the documentation](../addon/DOCS.md).

## Docker

Apps need the Supervisor, so the app store only exists on Home Assistant OS and Supervised.
Everywhere else this runs as an ordinary container — same image, same features, configured on the
command line instead of from an options screen.

`docker-compose.yml` in the repository root pulls the published image, so there is nothing to
build. Two values are yours to set — the address your devices will call, and your MQTT broker — and
they live in `.env` so they stay out of the repository:

```sh
cp .env.example .env   # then edit the two values in it
docker compose up -d
```

Compose refuses to start until both are filled in. To build from source instead, the compose file
has the line to uncomment.

The panel is then on port 8099. Note that it has **no authentication** of its own: as an app
it sits behind Home Assistant Ingress, and there is no Ingress here. The compose file explains how
to bind it to localhost instead if the machine is not somewhere you trust.

Every option of the Home Assistant app exists here as a flag or a `PETKIT_` variable:
see [Options](../addon/DOCS.md#options), and
[Ports](../addon/DOCS.md#ports) for what each port is for.

## From source

Not recommended outside development.

No isolation, no restart-on-failure, and you own the dependencies. Fine for development or a quick
look; use one of the two above for anything you rely on.

```sh
cd addon
pip install --require-hashes --no-deps -r requirements.lock   # the exact versions the image runs
python -m petkit_local.main \
    --port 8080 \
    --api-url "http://<your-host>:8080/6/" \
    --data-dir ./data \
    --no-ha
```

`--help` lists every flag; the useful ones are `--mqtt-tls` / `--mqtt-tls-port`, `--web-port`,
`--offline-timeout` and `--debug`. `--no-ha` turns the Home Assistant side off entirely — drop it and
pass `--ha-mqtt-host` to publish entities. Each flag can be an environment variable instead:
`PETKIT_` and its name, as in `PETKIT_API_URL` or `PETKIT_NO_HA=true`. A flag wins over its variable.
