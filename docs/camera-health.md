# Inspect camera freshness offline

From the repository root, run these commands in the existing Python environment.

```sh
mkdir -p artifacts
.venv/bin/python -m apps.sensing.cameras.health > artifacts/camera-health.html
```

Open `artifacts/camera-health.html` locally with JavaScript enabled. No server, network,
configuration, recording or hardware is needed. The file contains only invented
checkpoints and generated JPEG test cards. Do not stage the output. This is
a separate view of the [camera bench](camera-bench.md). It reuses the view
identities, freshness interval and procedural targets without opening a decoder.

## Independent review walkthrough

Choose any checkpoint from the timeline or use Previous and Next. Select a
camera in the four-view summary to jump to its evidence. The miniature strips
show each checkpoint in order. Solid marks are fresh, hatched marks are stale,
and hollow marks are unknown. The taller mark shows the current checkpoint.
Spacing represents checkpoint order, so use the timestamps to measure gaps.

Each jump
restores all four views at that instant, including the marker positions for
accepted frames. Try the same jumps in reverse. Check keyboard navigation,
visible focus, and readability without horizontal scrolling at 320 CSS pixels.

- **0.50 → 1.10 s:** restart clears the reference preview. The first new
  acquisition is at 1000 ms in epoch 2.
- **2.10 s:** the fixed camera has a fresh, intentionally blank blue scene.
  This fixture label is not occupancy detection.
- **3.10 → 3.30 s:** the reference expires. A prior epoch, a reordered frame
  and a unique but expired frame are ignored. Age continues from 1000 ms;
  the cause of the missing timely frames is unknown. At 4.10 s a fresh frame
  restores the preview.
- **5.10 → 6.10 s:** the fixed camera's simulated clock offset grows from
  400 to 800 ms. Its new estimate is 900 ms old ± 1200 ms; even the previous
  estimate can no longer establish freshness. Neither preview is shown.
- **7.10 s:** the fixed camera resynchronizes (offset 0 ms, uncertainty
  ±20 ms). A separate injected device interruption hides both C246D previews.
- **8.10 → 10.10 s:** a delayed wide frame at 7120 ± 20 ms could have been
  acquired at the 7100 ms outage onset. It cannot restore the preview. Wide
  recovers at 9.10 s and telephoto at 10.10 s. Simultaneous silence alone would
  not establish a common cause.

## Time model and checks

`replay()` returns ordered snapshots. All times are integer milliseconds from
an invented origin. The checkpoint is receipt time for any arrival; subtract
its fixture offset from the source clock to get acquisition time. `sim:` keys
identify source, epoch and source timestamp. Age and evidence on each card
refer to the last accepted acquisition, not the ignored arrival below it.
Only explicit restart changes epoch. Within it, both the source timestamp and
corrected acquisition must strictly advance relative to the last accepted frame.
A revised offset cannot revive a duplicate. Future acquisitions are rejected.
After an injected outage each view must independently supply a frame whose
acquisition minus uncertainty is strictly later than the recorded onset.

Replay time cannot go backwards; events may share a checkpoint. Times must be
nonnegative integers exactly representable in the browser (up to 2⁵³ − 1);
offsets may be signed, epochs start at 1. Invalid clock steps raise an error,
while malformed arrivals are ignored without copying invalid timing data.

Age ≥ 2000 ms is stale; if only the upper age bound reaches that limit,
freshness is unknown. That uncertainty warning ends when nominal age expires;
it is not a diagnosis of frame loss. No scene is inferred through either gap.
There is no interpolation between checkpoints.

```sh
.venv/bin/python -m unittest apps.sensing.test_camera_health -v
make check-cameras
make test
```

The focused checks compare two normalized runs and the embedded trace. The
broader checks include synthetic loopback peers. Independent browser review
and any approved hardware acceptance are separate: no physical clock error,
buffering, frame loss rate or lens synchronization has been measured here.

**Rollback:** close and delete the generated file. Revert the isolated replay
module, template, test and this guide to remove the feature. No service,
dependency, database or contract needs restoring.
