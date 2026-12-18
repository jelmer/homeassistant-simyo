# Home Assistant Simyo integration

A custom Home Assistant integration that polls the [Mijn Simyo](https://mijn.simyo.nl/)
app API and exposes balance, data, voice, SMS, and out-of-bundle costs as sensors.

## Status

Unofficial. The integration uses the same private app API that the Mijn Simyo
iOS/Android app talks to (`https://appapi.simyo.nl/simyoapi/api/v1`). Simyo
does not publish documentation for this API, so the integration may break if
they change it.

The login endpoint (`POST /sessions`) and the `balance` and `usage` endpoints
are confirmed to exist and respond to the headers and authentication scheme
this integration uses. The exact JSON shape of the `balance` and `usage`
responses, however, was not available at build time. The sensor platform
therefore probes a few likely field paths. If a sensor stays `unknown`,
enable debug logging for the integration, find the right field in the logged
payload, and open an issue (or patch `sensor.py`).

## Installation

1. Copy `custom_components/simyo` into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration** and pick **Simyo**.
4. Enter your Simyo phone number (e.g. `0612345678`) and your Mijn Simyo password.

## Sensors

| Sensor | Source endpoint |
| ------ | --------------- |
| Balance | `balance` |
| Data used / remaining | `usage` |
| Voice minutes used / remaining | `usage` |
| SMS used / remaining | `usage` |
| Out-of-bundle costs | `usage` |

The raw payloads are not published as sensor attributes, since attributes are
recorded in the history database and visible to every user of the Home
Assistant instance. They are written to the log at debug level instead.

## Polling

The integration polls every 5 hours. There is no way to push from Simyo.
