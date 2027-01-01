# Explore synthetic radar points

See what a viewer may claim when a point cloud is empty, stale or missing. Every point is invented. No device, SDK, account or network is involved.

After `make setup`, run this from the repository root.

```sh
.venv/bin/python -m apps.sensing.radar --open
```

It writes one self-contained page to `artifacts/radar-explorer.html`. Without `--open` it only writes the file.

Add `#empty@0` to the end of the page address. This opens **Empty, then silent** at the start, before any frame has arrived. Then press **Next change** three times.

1. **0.25 s** The first frame is fresh and has points.
2. **4.25 s** The frame is fresh but has no points.
3. **10.00 s** There are still no points to draw, but the last frame is stale and the state is unknown.

Any scene and time work the same way, such as `#dropped@8`.

## What each state means

| State | Evidence | Plot |
|---|---|---|
| Fresh frame with points | Accepted frame at most 1 s old | Solid points |
| Fresh frame, no points | Accepted frame at most 1 s old with an empty list | Clear background |
| Stale | Last accepted frame is over 1 s old | Hatched, with last known points hollow |
| Missing | No frame was ever accepted | Hatched, no points |

Stale and missing are both unknown. No points does not prove an empty room because radar can omit a still target. Age counts from acquisition, so a delayed frame can be stale when it arrives. The one-second limit is a placeholder.

## Scenes

| Scene | What to check |
|---|---|
| Doorway walk | A walker passes through the opening at 8 s. A second target stays still. |
| Empty, then silent | The same blank plot changes from observed to unknown. |
| Dropped frames | A short gap is counted. A long one becomes unknown. |
| Delayed frames | Late data does not become current. Older arrivals are discarded. |
| Sensor restart | Sequence numbers start again. A walker already in the doorway is not a new arrival. |
| Invalid points | One bad point rejects its whole frame and does not refresh the age. |
| No stream | The state stays unknown throughout. |

**Skipped numbers** counts sequence numbers passed over without an accepted frame. Rejected frames and frames that later arrive out of order can therefore count twice, once as skipped and once under their own label.

The axes are room coordinates in metres: x from left to right, y away from the sensor and z above the floor. Valid ranges are −3 to 3, 0 to 6 and 0 to 3. Dotted brown outlines show scripted positions, not radar output.

The [receiver](../apps/sensing/radar/stream.py) decides freshness and the page only draws its results. Each [scene](../apps/sensing/radar/scenes.py) also feeds the existing [doorway scorer](commissioning.md#rehearse-the-doorway-trial). The scorer uses exact arrival and expiry times, so it also sees gaps too short for the page's 0.25 s steps. Any unknown millisecond or restart makes that whole second unavailable. A crossing near broken coverage is lost, not missed.

## Verify

```sh
.venv/bin/python -m unittest apps.sensing.test_radar -v
make demo-zones
make test
.venv/bin/python -m apps.sensing.radar
CHROMIUM_PATH="$(command -v google-chrome)" node apps/sensing/radar/browser.cjs artifacts/radar-shots
```

The browser check needs Node 22 or newer and a local Chrome or Chromium, but no packages. On macOS, set `CHROMIUM_PATH` to the binary inside the app bundle. It checks four widths from 320 to 1280 px and saves synthetic screenshots in the ignored `artifacts` folder. It is not part of `make test` or CI.

## What this does not show

- Real detection, range, accuracy, point density or still-target behavior.
- Radial velocity. The frame format here is private to the explorer and is not a shared contract. For TI packets and the mount transform, see [Decode one ODS packet format offline](ods-decoder.md).
- Restart detection on hardware. These frames carry an explicit session name. A real adapter needs its own evidence of a restart.
- Clock error. Acquisition and arrival share one replay clock in whole milliseconds. The receiver refuses a time that is invalid or runs backwards.

Hardware acceptance stays separate. Follow the [commissioning gates](commissioning.md) after approval.

## Rollback

Roll back the [ODS decoder](ods-decoder.md#rollback) first. Then remove `apps/sensing/radar`, `apps/sensing/test_radar.py` and this guide. Nothing else imports them. Delete `artifacts/radar-explorer.html` and `artifacts/radar-shots` if you generated them.
