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

This example does not perform health or safety monitoring. The diary has no live inputs, stored history, correction API or device control. The [design](../../docs/architecture.md) covers future deployment requirements. Stop the demo or revert this change to roll back. The normal speech bridge never imports the diary.

## Private behavioral experiment

Run `make demo-behavior` for the [standalone timeline and evidence inspector](../../docs/behavior.md). It uses invented mechanical motion. Its in-memory evidence API, local review and scoring are isolated from the joint demo, camera monitor, zones and shared contracts.

Run `make demo-calibration-ui` to inspect the synthetic estimates and failures. Run `make demo-calibration` for the [learned cue trial](../../docs/calibration.md). The calibration API accepts already decoded bursts with explicit opt-in. No deployment is included.

## Camera commissioning

Run `make demo-cameras` for the [synthetic monitor](../../docs/camera-bench.md). Run `make check-cameras` for a bounded recovery check. Both are independent of the diary and zone display.

## Zone evidence pilot

Run `make demo-zones` for the synthetic doorway comparison and `make test` for
the [Frigate poll](zone_bridge.py), [validator](zones.py) and [actual template](zones.jinja)
with simulated peers. The [bench guide](../../docs/commissioning.md) covers the
optional C5 and ODS paths. None of these feeds the diary or voice. There is no
installed service, recorder, transport, device driver or authentication layer here.

### Frigate to private display

A trusted caller supplies `read_json(path, params)` for an authenticated, uncached
local GET. Bound response bytes and total request time, disallow redirects and
convert failed status, decoding and transport errors to `ValueError` or `OSError`.
Keep raw responses out of logs. Use a fixed camera allowlist and a private
display. Never expose Frigate's internal API or an unauthenticated bridge.

```python
from apps.sensing.zone_bridge import poll_camera

def display_attributes(read_json, verified):
    return {"cameras": {
        name: poll_camera(name, read_json, coverage_ok=name in verified)
        for name in ("approach",)
    }}
```

`verified` starts empty. Only include a camera while authorized access, person
tracking, clock agreement and complete event history are independently verified.
For example, [Frigate 0.18.4's event writer](https://github.com/blakeblackshear/frigate/blob/v0.18.4/frigate/events/maintainer.py)
can omit events without clips or snapshots. Test a known event and recheck after
configuration changes, clock jumps or restart. If history is unavailable, leave
coverage disabled. Do not enable recording to make this check pass.

Each poll checks [service time and camera stats](https://github.com/blakeblackshear/frigate/blob/v0.18.4/frigate/stats/util.py)
and requests up to 100 person events for one camera, without thumbnails.
When Frigate reports connection quality, only fair or excellent passes.
[The API](https://github.com/blakeblackshear/frigate/blob/v0.18.4/frigate/api/event.py)
filters `after` by start time, so this small pilot omits the cutoff. A full
page always means uncertain coverage. Busy cameras with long histories will
need another source or a complete bounded index before this is useful.
A fresh stats response cannot detect an independently cached events response.

Configure the private HA sensor to poll every 30 seconds, use state `ok` on
success with the `cameras` attribute above, and become unavailable on failure.
An empty per-camera record means unknown. Keep acquisition and upstream stats
times intact on retries. Replace the first three settings in `zones.jinja` with
unique synthetic-to-private mappings in a private copy and use it as the
`zones` attribute of a state-based template sensor. The earlier FPS and
`people_seen` example is incompatible. Update reader and template together.

Binary inputs need `on` or `off` **and** a numeric `sampled_at` attribute
on that state, set by the source adapter on each healthy sample. Use UTC Unix
seconds throughout. Missing, future or stale samples give `unknown`. Repeated
HA writes, a held value and reconnecting into `on` cannot prove a new activation.
Stock binary entities without the timestamp need a separate adapter.

| Display state | Meaning of `at` |
|---|---|
| `active` / `quiet` | Last healthy sample, independent of when the value changed |
| `person_seen` | Latest qualifying closed event end, younger than 120 seconds. A past event cannot establish current presence |
| `track_open_unconfirmed` | Zero. An open event takes precedence, with no claim about the latest detection |
| `no_recent_event` | Zero. Verified query returned no qualifying recent event |
| `unknown` | Zero. Missing, expired, incomplete or invalid evidence |

Camera evidence expires 90 seconds after the **upstream stats time** or at
event expiry, whichever comes first. Binary samples expire after 90 seconds.
These are pilot settings. [HA templates](https://www.home-assistant.io/docs/templating/)
can refresh late. At display time suppress any row at or beyond `expires_at`
(including zero) and invalidate on clock changes. Never infer vacancy, identity,
sleep or a trajectory from these rows. Do not use this view for alerts or control.

Before an authorized installation, agree on shared spaces, visible disable
controls and viewers. Exclude the bridge, input and derived entities from
[Recorder](https://www.home-assistant.io/integrations/recorder/) and check
diagnostics and backups separately. Test offline, stale, held and recovery
states privately. For rollback stop the poller, remove the private cards and
template, restore the previous bridge and entity configuration together, then
validate and reload. Verify independent voice and diary demos.
