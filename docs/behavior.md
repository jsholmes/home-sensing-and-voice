# Offline behavioral replay

This is an engineering test with a **mechanical simulation**. No infant detector, validated feeding model, real-world accuracy or live connection is included. All estimates are provisional and observational. The crib track describes support only. It gives no feeding guidance. Nothing here assesses intake, sufficiency, latch, breathing, sleep stages, health or safety, or substitutes for supervision.

For a separate opt-in path that learns from reviewed decoded examples, see [local calibration](calibration.md). Run `make demo-calibration-ui` for its synthetic textile timeline. It uses the same temporal engine and viewer. The browser check exercises both timelines.

## Try it

Use Python 3.12 from the project root. Setup retrieves the hash-locked dependencies. The demo and scorer need no service or account.

```sh
make setup
make demo-behavior
make evaluate-behavior
make test
make demo-voice
```

Open the printed file URL in a browser. Select 03:20 to examine simultaneous apparent feeding and sleep, then 06:20 to inspect the outage. Drag, tap or use arrow keys. Select an evidence cue to find its other occurrences. The diamonds mark the replay rule being met. A correction is a separate review layer in tab memory. Reload to discard it. No raw frames, external resources or network service are in the file.

For UI regression use the existing locked camera test dependency and an installed Chrome executable.

```sh
npm ci --prefix apps/sensing/cameras --ignore-scripts --no-audit --no-fund
CHROMIUM_PATH="$(command -v google-chrome)" make check-behavior
```

On macOS set `CHROMIUM_PATH` to `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`. The test runs on a disposable browser profile, exercises mouse, touch, keyboard and corrections, checks widths down to 320 px, and fails on extra page requests or web storage.

## Boundaries

- Only synthetic scenes are wired to the commands. No URL, source discovery, file picker, upload, recorder, media archive, network route, external model, identity or automation. The generator embeds only a synthetic replay into `artifacts/behavior.html`. Do not put private evidence in HTML, logs, prompts, telemetry or test output.
- [The adapter](../apps/sensing/behavior/adapter.py) defaults off. An enabled caller supplies already decoded in-memory Pillow images or PyAV VideoFrames, 2–32 per burst, up to 4096 × 2160 pixels in area each. The caller owns and releases its buffers. No conversion of media paths, timestamps from filenames or retained image state. Use trusted, already decoded inputs only.
- Ordinary frames yield normalized mean absolute luminance change and minimum contrast. The adapter and direct shape extractor both withhold all semantic cues on consecutive identical luminance frames. The adapter flags these as a possible freeze and low contrast as poor input. Neither proves a failed camera. Re-encoded clips, noisy freezes and clock drift need independent upstream checks. No target, support, eyes, sleep, contact or feeding is inferred from these measurements.
- The simulator explicitly selects the separate [geometry extractor](../apps/sensing/behavior/vision.py). An enabled flag is a software gate, never consent. This in-process API assumes a trusted caller. There is no authenticated sharing interface. Keep the existing v1 demo, previews and zone bridge separate.

For an optional relative-motion measurement, pass `regions=Regions((25, 25), (66, 55))` from [vision.py](../apps/sensing/behavior/vision.py) using two generic patch centers in a suitably sized frame. The tracker matches each initial 16 × 16 texture within six pixels by mean absolute error and subtracts common displacement. `relative_travel_px` is the peak residual. Low texture, ambiguous matches, nearby patches, boundary hits and large errors yield null. Scale, rotation, parallax, occlusion and bad region selection can confound it. Neither patch is assigned to a person. This diagnostic cannot turn on the semantic simulation or supply behavioral votes.

### In-process example

```python
from PIL import Image
from apps.sensing.behavior.adapter import analyze
from apps.sensing.behavior.engine import Stamp, infer

frames = [Image.new("L", (80, 60), value) for value in (32, 64)]
stamp = Stamp(t=0, received=0, view="A", session=0, seq=0)
assert analyze(frames, stamp) is None
sample = analyze(frames, stamp, enabled=True)
assert sample is not None and sample.status == "poor"
assert infer([sample], as_of=0)["rows"][0]["sleep"] == "unknown"
```

## What the simulation tests

The [renderer](../apps/sensing/behavior/shapes.py) draws nine ordered monochrome samples at 100 ms spacing of a sliding mechanism per view per tick. A moving distractor, mirrored view, rocking, varying position and brightness, covers and a separate sliding component challenge pixel measurements. One tick represents a sampled window every ten seconds. Bursts are independently rendered, without continuous video between samples.

The simulation adapter checks the supplied relative cadence before classification and rejects repeated bursts per view with a process-local hash excluded from reports. It cannot authenticate the supplied clock or detect all replay. A background-colored cover over the entire target is indistinguishable from an empty rig. Partial remnants invalidate absence.

Only pixels enter the geometry extractor. It measures projections, changes in shutter separation, displacement relative to a base, repeated clamp motion, contact and the shape of the adjoining part. A rounded solid represents a breast cue, an elongated tool a bottle cue, and a loop a pacifier. A truncated connector or unresolved fragment cannot exclude a pacifier or identify a method. The classifier requires the full native width and height of each rig part and tests density and the contour opposite the point of contact. These conventions, scale and cadence are specific to this simulation. They have no anatomical or learned basis. The fixture does not test real occlusion, person association or natural movement. Render parameters, seeds, scene names and reference intervals never enter the detector.

[Evidence and replay](../apps/sensing/behavior/engine.py) use strict immutable observations with nullable cue fields. Pass a bounded batch to `infer(events, as_of=elapsed_seconds)`. One replay covers less than a day. Assume views A and B are synchronized on the same single target. Use integer seconds from a common origin, aligned ten-second ticks, increasing session numbers on reconnect and increasing sequence numbers per session. A view supplies at most one burst per tick.

- Exclude later captures and receipts. Keep the first valid receipt of identical content. Reject conflicting IDs, ambiguous slots, sequence regressions, uncertainty above 500 ms, negative delays and receipts ten seconds late or more. Missing samples stay missing. A healthy view can resolve an obscured one. Conflicts suppress the affected axis. Agreement does not multiply confidence.
- Sleep needs three adjacent observations of closed shutters and low relative movement. Two open observations support wake even if still. Both a wake and an observed interruption of activity require two successive samples before they can bound the opposite state. Independent movement alone cannot prove waking. Support can change while sleep continues.
- Activity needs two adjacent observations combining contact, rhythmic motion and exclusion of a pacifier in the same view. Proximity and settling alone fail. Contact without rhythm and explicit exclusion of both shapes yield unknown activity. A pause splits confirmed runs. A method needs its own positive contacting shape over two observations. Missing or conflicting method evidence during activity yields uncertain. With insufficient activity evidence the method is unknown. A hidden bottle never implies breast. Non-feeding rhythmic contact can still fool this proxy.
- Continuity requires a common supporting view and session between successive samples on that axis. Overlapping handoffs can continue. Disjoint views and blind gaps split estimates, with no identity matching. A transfer never proves waking. Positive activity can coexist with sleep.
- Earlier rows may be revised on confirmation. Observation time locates each sample. Confirmation time is the first receipt completing the required sequence through an overlapping view. Samples at 0, 10 and 20 seconds arriving at 9, 19 and 29 can confirm a feed at 19 and sleep at 29. Short candidates stay provisional. Start and end are half-open **sample bins**, not precise transition times. Onset and offset pairs bracket adjacent observations, expanded for accepted clock uncertainty. A null endpoint is unbounded at a gap, restart or replay edge. No calibrated probabilities. These durations are test settings only.

## Read the score

[The evaluation](../apps/sensing/behavior/evaluate.py) has a separate 71-tick script and seed, with hand-specified reference spans that include hidden time. These are software holdouts from the same generator, with no training or independent real-world validation. A, B, both views and an always-unknown baseline use the same windows. Each wrong or unknown tick costs one. Missed positive ticks include abstentions. Method counts include unknowns during reference feeds and false methods outside feeds.

Match positive runs to reference events one-to-one in chronological order. Maximize match count at intersection over union of at least 0.30, then total overlap ratio. An extra fragment counts as an extra event. Compare missed and extra counts alongside absolute start/end errors on matched sample bins, signed confirmation delay and duration bias. Null timing means no matches. The short nap, blind gap and partial visibility are intentional tests of failure. Do not choose a detector by matched timing alone.

The last twelve ticks deliberately break the simulation assumptions. Six show quiet wakefulness with closed shutters and six show non-feeding rhythmic contact with an unresolved object. Both resemble positives elsewhere. The two-view rules falsely mark six ticks on each axis. They match one of two sleep events with three extra runs and all three feeding events with one extra run. Seed variation tests the software against cosmetic changes only. This fixed choreography cannot estimate generalization.

## Evidence and future validation

[Long et al.](https://pubmed.ncbi.nlm.nih.gov/30832392/) used infrared motion and polysomnography in a small laboratory study. [Home video scoring](https://pubmed.ncbi.nlm.nih.gov/37716834/) shows why wake detection needs separate evaluation. Neither validates held sleep here. [Zhu et al.](https://arxiv.org/abs/2303.16867) studied non-nutritive sucking. A [jaw motion study](https://pmc.ncbi.nlm.nih.gov/articles/PMC4752004/) used a sensor and dedicated views. These results cannot establish feeding method from room video.

Before any real input, require separate approval and informed consent from all affected caregivers for each purpose, especially feeding, with an immediate visible stop, revocation and verified deletion. Check the entire path before any connection. A shared Frigate feed may create snapshots, previews, recordings, captions and event records. Every go2rtc consumer can retain a copy. Home Assistant can retain attributes, histories and backups. Require an isolated, access-controlled input outside shared recording and caption paths. Keep evidence, inference and review private, with no MQTT, voice, HA or shared display output. Verify device storage, caches, diagnostics, retention and backups separately. If isolation cannot be verified, stay offline.

After separate approval, first determine whether two blinded reviewers can even observe the cues in whole sessions. Keep disagreements and earliest/latest bounds. Include quiet wakefulness, contact naps, soothing, occluded methods, darkness, handoffs, multiple people and outages. Partition by participant, session, day and camera setup before tuning. Compare single views, fusion and abstention on the same held-out periods. Report agreement, coverage, wake specificity, method confusion, erroneous joins/splits, latency, interval containment and error distributions by context and visibility. Plan deletion of derived records and any separately approved review material before collection.

For rollback close the tab, remove the generated HTML and revert the milestone commit. No migration, credentials or service shutdown are needed. Verify `make demo-sensing` and `make demo-voice`.

## Nap and wake rehearsal for a fixed view

Two small interfaces let you test a single view and a personal alert policy without a camera, account, network, or diary. They are separate from the simulated timeline above. Use the project environment after setup.

```sh
.venv/bin/python -m unittest apps.sensing.test_transitions apps.sensing.test_delivery apps.sensing.test_estimate_routing
```

[TransitionDetector](../apps/sensing/behavior/transitions.py) consumes one monotonic observation at a time. An upstream adapter must check source continuity, occupancy and visibility, then supply the cues. A missing face is unknown. Only positive evidence of an empty view can establish an empty baseline. Eye cues alone cannot identify a person.

| Evidence | Provisional result |
|---|---|
| Visible subject, closed eyes and little motion for 120 seconds | Possible nap. A transition requires an earlier confirmed awake or empty view. |
| Visible subject and open eyes for 30 seconds | Possibly awake. A wake event requires a previous possible nap. |
| One clearly empty sample | Retire an occupied baseline immediately. Leaving never produces a wake event. |
| Empty for 10 seconds | Confirm empty. An arrival can begin a new estimate. |
| Hidden eyes, subject still visible | Report unknown and restart confirmation. Prolonged ambiguity clears the baseline. |
| Lost occupancy, blocked, frozen, stale or interrupted video, a moved camera or new epoch | Rebuild the baseline in silence. |

Sample near 1 Hz. At least 80% of the run must be covered, crediting each interval with at most one second. A duplicate or older sequence adds no evidence. A source failure can invalidate even the latest unchanged sequence. After a full confirmation interval of contradictory but sparse evidence the prior baseline is discarded. Continuing the same candidate can delay silent recovery because coverage spans the whole run. The first confirmed state after startup or a reset is silent. Only a confirming observation can carry an event. These durations are engineering defaults. They have no demonstrated accuracy for real sleep. Glare, occlusion, quiet wakefulness, eye detail, another person entering the frame and changes of pose can all cause errors. Held naps and feeding require separate evidence.

[DeliveryRouter](../apps/sensing/behavior/delivery.py) receives an opaque event ID, an estimate kind, a monotonic creation time and an optional lifetime. Use fresh IDs for new changes and preserve IDs and creation times on repeats. Supply recipient handles and explicitly enabled channels. The default enables none. One synchronous callback simulates each attempt. Only a definite rejection permits a fallback. Acceptance says the provider took the request. An exception, timeout or ambiguous response stops further attempts for that recipient. Actual handset receipt remains unknown.

Mute, quiet time, cooldown and deduplication apply per recipient. A suppressed event stays consumed, even across a preference change, for the maximum event lifetime. A full table suppresses new attempts. After space frees, only events created later than the latest overflow are eligible. This can also suppress a delayed unrelated event. Serialize access. The dispatch clock is a snapshot. Any external adapter must recheck expiry, authorization, enablement and current source state immediately before each side effect. Never queue an old event for replay on restart. Keep addresses, identifiers, free text, images and credentials out of the event and the repository.

See [the combined synthetic test](../apps/sensing/test_estimate_routing.py) for the full path through a frozen source, silent recovery, a muted recipient and a fallback. To roll back, stop the caller and discard both in-memory objects. The modules install no hooks or services, change no shared contracts and write no history.
