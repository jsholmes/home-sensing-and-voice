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

## Live zone evidence pilot

The optional [zone adapter](zones.py) and [Home Assistant template](zones.jinja)
are separate from the simulated diary. Keep the site map, entity names, credentials
and observations outside this repository. Use shared spaces by agreement, show
household members the map, and restrict access to authorized viewers. A private
display is the intended consumer. No spoken announcements or control actions.

### Wire up the reader

1. In a trusted local process, request recent Frigate events without thumbnails
   and read camera statistics. Limit the result size. Treat a failed request as
   unavailable. A truncated history can miss a detection. Do not expose the
   internal Frigate API, live imagery, or model service.
2. Import `camera_evidence` from `apps.sensing.zones`. Use an explicit camera
   allowlist. In this synthetic example the bridge already has decoded responses.

   ```python
   import time
   from apps.sensing.zones import camera_evidence

   feeds = stats["cameras"]
   fps = {}
   for camera in ["approach"]:
       c = feeds.get(camera, {})
       fps[camera] = min(c.get("camera_fps", 0), c.get("process_fps", 0))
   result = {**fps, "people_seen": camera_evidence(events, fps, time.time())}
   ```

3. Poll the authenticated bridge every 30 seconds with a local HA sensor.
   Use a numeric feed count as its state and include each camera FPS field and
   `people_seen` as JSON attributes. On failure publish unavailable. Copy
   `zones.jinja` into a private template sensor's `attributes.zones` block.
   Edit the first three lines for unique zone names, camera keys and bridge ID.
   Use a fixed sensor state such as `ready`. Validate config before reloading.
4. Read the resulting list of `zone, source, state, at` records. Times are UTC
   Unix seconds. Zero means no usable timestamp. A binary input reports active,
   quiet or unknown. Its timestamp is the last state change, which can predate
   the current activity. Sensor hold times vary. An active sensor cannot identify
   a person and a quiet sensor cannot establish that a room is empty.
5. A camera timestamp is the event end, or the start for an open event.
   It expires after 120 seconds. An open track can therefore disappear from this
   recent-events view. Recheck freshness at read time because HA templates with
   now() can take another minute to refresh. Drop stale bridge observations after
   90 seconds. Never use these observations for safety or access decisions.

### Pilot and handoff

Compare an approach camera, an adjacent motion sensor and a camera-blind zone.
A motion activation within 60 seconds of a person event is a coincidence to
review. Test both directions, two people crossing, a passerby and a disconnected
sensor. Record missed transitions and false matches separately. No continuous
track or identity follows from timing alone. A binary radar presence entity can
use another zone key. Coordinate calibration, clock alignment and multi-target
tracking need separate work. Keep raw radar captures local.

Run `make test` and check the HA template privately with an offline bridge,
a delayed event and a held sensor. The unit tests cover only the Python adapter.
HA may retain entity attributes in its recorder. Review retention and exclude
derived entities if needed. To roll back, remove the private template sensor
and its cards, restore the previous bridge and sensor attributes, then validate
and reload. The synthetic diary and voice paths need no changes.
