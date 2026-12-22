# Synthetic diary replay

From the repository root run `make setup`, `make test` and `make demo-sensing`. The joint demo starts a temporary loopback service for each frozen time, runs the [voice client](../voice/diary.py) and stops the service. No microphone, camera, identity, key, internet service or Home Assistant instance is involved.

| UTC on the invented day | What an authorized private display should show |
|---|---|
| 10:11:30 | Unknown during transfer, with last observation at 10:10:55 |
| 10:35:00 | About 30 to 33 minutes, assuming sleep continued during transfer |
| 10:39:00 | Unknown after explicit outage, with last observation at 10:38:58 |
| 10:47:00 | Most recent observation suggests awake |
| Service stopped | Diary unavailable. Ordinary temperature lookup still returns the synthetic reading |

## Reproduce one view

Run `.venv/bin/python -m apps.sensing.service --at 10:35:00` on its own. It prints a loopback URL with a temporary port. Use the same port for the following GET requests. Stop with Ctrl-C.

- `/v1/status` returns two anonymous occupancy views, each with its latest usable timestamp and quality.
- `/v1/context?site=demo&room=b` returns one room. Empty, unknown and occupied are distinct. There is no identity lookup.
- `/v1/sleep/current?site=demo` returns the current provisional estimate. The demo clock stays at the requested time. A real wall clock will reject a stale result.

The [v1 models](../../contracts/v1/sensing.py) validate times, gaps, freshness, onset order and allowed fields. Regenerate [the JSON schema](../../contracts/v1/sensing.schema.json) with `.venv/bin/python -m contracts.v1.sensing > contracts/v1/sensing.schema.json`. The schema documents record shape. Use the Python validators for cross-field rules.

## How the replay works

The [fixture](replay.py) supplies synthetic labels, including a corroborated transfer. There is no classifier. Ignore observations that have not arrived, reject conflicting duplicates by source, session and sequence, then sort in event order. Revision counts unique visible inputs. A possible onset followed by sustained-sleep evidence bounds the start. Only an explicit transfer to the other room within 90 seconds followed by a match within 60 seconds preserves the interval. The gap stays visible. A restart, conflicting evidence or missing heartbeats break continuity. These durations and the ten-second expiry are fixture settings. No probabilities are calibrated.

Voice uses a 200 ms total deadline, reads at most 8 KiB of response body, checks the time again after the request and never follows redirects. It requires both an independently authorized caller and private output before fetching. Those inputs are simulated here. No speech, real user authentication or live model tool is connected. The HTTP subset only serves fabricated data. Loopback alone cannot protect a real diary from local processes.

This example does not perform health or safety monitoring. There is no sensor integration, stored history, correction API or device control. The [design](../../docs/architecture.md) covers future deployment requirements. Stop the demo or revert this change to roll back. The normal speech bridge never imports the diary.
