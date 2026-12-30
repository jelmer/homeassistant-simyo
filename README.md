# Home Assistant Simyo integration

A custom Home Assistant integration that polls the [Mijn Simyo](https://mijn.simyo.nl/)
app API and exposes balance, data, voice, and out-of-bundle costs as sensors.

## Status

Unofficial. The integration uses the same private app API that the Mijn Simyo
Android app talks to (`https://appapi.simyo.nl/webapi/api`), and identifies
itself as that app. Simyo does not publish documentation for this API, so the
integration may break if they change it.

It logs in with `POST /v1/sessions`, and reads the prepaid balance from
`GET /v1/overview/prepaid` and usage from `POST /v2/usage.aggregated`. The
fields it reads were taken from the responses for one prepaid account with a
data bundle. If a sensor stays `unknown` or fails on your account, run the
check script below with `--show-data`, find the right field in the payload,
and open an issue (or patch `sensor.py`). Leave out tokens and personal details
when you share a payload.

## Installation

With [HACS](https://hacs.xyz/):

1. In HACS, open the menu, choose **Custom repositories**, and add
   `https://github.com/jelmer/homeassistant-simyo` with type **Integration**.
2. Search for **Simyo** in HACS and download it.

Without HACS, copy `custom_components/simyo` into your Home Assistant
`config/custom_components/` directory.

Then:

1. Restart Home Assistant.
2. Go to **Settings → Devices & Services → Add Integration** and pick **Simyo**.
3. Enter your Simyo phone number (e.g. `0612345678`) and your Mijn Simyo password.
4. If two-factor authentication is enabled for your account, enter the code Simyo sends you.

The session is stored with the integration's configuration, so restarting
Home Assistant does not need a new code. Treat backups of your configuration
as confidential: they hold your password and that session.

When Simyo ends the session, the integration logs in again by itself once. If
that needs a new code or the password is refused, it stops trying and asks
you to re-authenticate, rather than have Simyo send a code on every poll or
restart.

## Sensors

| Sensor | Source endpoint |
| ------ | --------------- |
| Balance | `v1/overview/prepaid` |
| Data used / remaining | `v1/overview/prepaid` (the data bundle) |
| Voice used | `v2/usage.aggregated` |
| Out-of-bundle costs | `v2/usage.aggregated` |
| Data bundle size / end / auto-extend | `v1/overview/prepaid` (the data bundle) |
| Out-of-bundle data / voice | `v2/usage.aggregated` |
| Unread activities | `v1/overview/prepaid` |
| Open reminders | `v1/overview/prepaid` |
| Data usage updated / voice usage updated | both |

Voice used and the out-of-bundle sensors cover the current calendar month. Without
a data bundle, data used is this month's usage and data remaining stays
`unknown`. Simyo does not report remaining minutes or SMS counts.

Open reminders counts the notices the app shows as needing attention, such as
an unpaid invoice. Simyo can take days to update the voice figures; the two
"updated" sensors show how old the numbers are.

The balance only exists for prepaid numbers. On a subscription the balance
sensor stays `unknown` and the other sensors keep working.

The raw payloads are not published as sensor attributes, since attributes are
recorded in the history database and visible to every user of the Home
Assistant instance. They are written to the log at debug level instead, with
every value hidden except for fields known to be harmless.

## Checking against a real account

The tests run against a local stand-in for the Simyo API. To check the login
against your own account, run this from a checkout, in a terminal:

    python3 -m tools.verify_login

It logs in, asks for the verification code if Simyo sends one, fetches the
balance and usage, and shows what each sensor would report. `--show-data`
also prints the raw payloads, and `--session-file` keeps the session between
runs so that not every run needs a new code.

## Polling

The integration polls every 5 hours. There is no way to push from Simyo.
