# Learn observable cues from reviewed bursts

Run `make setup` with Python 3.12, then `make demo-calibration`. This noninteractive trial trains two CPU models locally and prints synthetic interval estimates and scores as JSON. It needs no external service, account, model weights, GPU or camera. Run `make test` for regressions. Run `make demo-calibration-ui` and open the printed file URL for a self-contained timeline of synthetic session 139. This refits from generated examples, predicts cues for 128 unlabeled bursts and runs the same interval engine as the JSON trial. Only its synthetic estimates and fixed explanatory text enter `artifacts/calibration.html`. The viewer accepts no report, arbitrary input or model. Use `make demo-behavior` for the separate [mechanical replay](behavior.md) at `artifacts/behavior.html`.

Use the six jump buttons to inspect the trial. The annotations describe the fixed challenge after scoring. They are never input to prediction.

| Elapsed time | What to inspect |
|---|---|
| 01:30 | Crib nap with only one view of the relevant eye cue |
| 04:20 | Opens here with overlapping held sleep and apparent feeding. The first feed estimate begins 20 seconds late |
| 06:20 | Apparent feeding with a bottle proxy |
| 08:00 | Apparent feeding with uncertain method |
| 09:10 | False nap during quiet wakefulness |
| 09:50 | Unknown after loss of both views. The last reference nap is missed |

Select cues to highlight other occurrences. Corrections exist only until reload. With the [locked browser test dependency and Chrome](behavior.md#try-it), run `make check-calibration-ui` for this viewer alone or `make check-behavior` for both.

The [calibration API](../apps/sensing/behavior/calibration.py) learns pixel patterns for individual observable cues. Only [the existing temporal engine](../apps/sensing/behavior/engine.py) estimates sleep and apparent feeding. The API can consume ordinary decoded images. **No person has been used for training or evaluation.** The example calibrations apply only to generated textiles, with no evidence of accuracy on people. These provisional behavioral estimates offer no guidance about feeding or supervision and assess no health, intake, sufficiency, latch, breathing or safety. Crib is an observational support label only.

## In-memory example

Run from the project root after setup. This synthetic example uses separate training and query sessions. The predictor has no argument for review labels or an expected behavior.

```python
from apps.sensing.behavior.calibration import fit, predict
from apps.sensing.behavior.engine import Stamp, infer
from apps.sensing.behavior.textiles import Arrangement, TIMES, examples, layout, pictures

model = fit(layout("A"), examples("A"), enabled=True)
assert model is not None
events = []
for i in range(5):
    frames = pictures(Arrangement("rack", open=False), view="A", session=72, seed=900+i)
    stamp = Stamp(view="A", session=72, seq=i, t=i*10, received=i*10+1)
    event = predict(model, frames, stamp, frame_ms=TIMES, enabled=True)
    assert event is not None
    events.append(event)
    del frames
report = infer(events, as_of=41)
assert len(report["rows"]) == 5
del model
```

For a future **separately approved** study, replace only the example provider, pixel supplier and layout. No input loader is included. A trusted caller would supply the following in memory.

1. Define `Layout(view, size, boxes, period_ms=100)` once per locked view. Size is (width, height). Use integer pixel boxes (left, top, right, bottom) with exclusive upper limits and sides of 16–512 pixels. Dimensions must match the calibrated image exactly. Use the same crop, distance, lighting regime and cadence at inference. A changed viewpoint requires fresh calibration. Each view needs its own model. Frame registration, subject selection, identity and camera control are absent.
2. Supply an iterable of `Reviewed(session, frames, frame_ms, cues)` to `fit`. Use nine decoded Pillow L/RGB or PyAV video frames per burst. Relative integer sample times must begin at zero and advance by the configured period (25–500 ms). An example at 100 ms uses `tuple(range(0, 900, 100))`. Where PyAV presentation times exist, supply them on every frame with a positive time base. They must agree with relative times within 1 ms. With no presentation times the caller must verify cadence. The caller is responsible for continuity between bursts, including detecting restarted or reused source timestamps. Give each independent recording session a distinct nonnegative integer. Reserve whole sessions across **all** views before fitting. Keep correlated days, participants, overlapping windows and their transformations together. Never choose the split by frame.
3. Review the pixels independently of timing or desired outcomes. Supply a boolean `present` on every example. For present examples label only observable regions. Omit unreviewed fields. An explicit `None` supplies an ambiguous example that can veto a confident vote. Cover both classes within each session and vary backgrounds, clothing, positions, visibility, decoys and lighting independently of each cue. Each learned cue requires at least two examples per class in each of at least three sessions, up to 512 bursts per fit. These are software minimums. They cannot establish adequate sample size. Inspect `model.learned` for omissions.
4. For each new unlabeled burst call `predict` with a fresh `Stamp` and the same sample cadence. IDs and timestamps only gate, order and align evidence. Neither a session ID nor a clock is a classifier feature. Supply one sample per view per ten-second tick, in elapsed seconds with independently measured capture and receipt times. Align both views to the same target before calling `infer`. Use a new replay for a new session. Missing observations remain gaps.
5. Keep independent behavioral references separate through prediction. For a complete synthetic trial see [learned_demo.py](../apps/sensing/behavior/learned_demo.py). For a future approved validation, pass the completed report and a separate `Reference(naps, feeds)` to `score` in [evaluate.py](../apps/sensing/behavior/evaluate.py). Provide ordered nonoverlapping half-open spans in **tick indices** per axis. Each nap has a start and end. Feeds add a method string. Retain independent reviewer disagreements and plausible ranges outside this point-reference benchmark. Report performance per session and context with a complete observation horizon, including outages.

| Cue keys for boxes and reviews | Required visual evidence |
|---|---|
| `present` | Visible target against representative empty and distractor examples |
| `held`, `in_crib`, optional `crossing` | Support or movement through a region. The synthetic calibration omits crossing |
| `eye_open`, `relative_motion` | Visible aperture and movement in a registered region. Include shared motion negatives. The classifier cannot separate arbitrary camera motion |
| `contact`, `rhythm` | Visible association and repeated local movement. Include settling and non-feeding examples |
| `pacifier`, `bottle_shape`, `breast_shape` | Independent affirmative appearance examples and hard negatives. Object regions may share pixels with one another but must be disjoint from all non-object regions. Never mark breast from an absent bottle, posture or an obscured view |

An object observation alone never supplies activity. The engine requires contact, rhythmic movement and exclusion of a pacifier in the same view. Positive method evidence must persist with activity. Conflicts can produce uncertain method, and insufficient activity evidence leaves method unknown. A novel object can still yield apparent activity with uncertain method if the contact, rhythm and pacifier checks pass. Single missed or contradictory windows can fragment a real bout.

## What is fitted

The same descriptor code runs on training and query pixels. It checks contrast and pixel-scale noise, normalizes spatial grids, measures edges and computes temporal differences at several lags. Relative motion and rhythm use temporal features with a weaker appearance term. Each also has a separate appearance limit learned from distances to other sessions. A session cannot support a motion or rhythm answer when the patch looks unfamiliar, even if the timing matches. An opposing vote still vetoes consensus. This rejection is local to the cue. These are learned associations within registered regions, without tracking or a physical motion decomposition.

For each cue, compare examples with their nearest positive and negative neighbors in other balanced sessions. Require at least 70% separation in each class at a distance ratio below 0.78. Learn a distance limit from the successful within-class distances. At query time each training session has one vote. A majority must agree, with no opposing votes, within the distance limit and separated from opposites and explicit ambiguous examples. The thresholds are experimental. They produce no calibrated probability. Insufficient presence training fails the fit. Unlearned optional cues abstain.

Both entry points require literal `enabled=True`. Disabled calls return nothing. The diagnostic-only ordinary adapter stays unchanged. Bad formats, incompatible views or cadence, session reuse, freezes, short loops, invalid regions and matching training bursts suppress evidence or fail calibration. Each region must show changes in normalized appearance across the burst, so a moving clock outside it cannot turn a freeze into evidence of stillness. Slight vibration in the trial supplies variation even when the objects are still. This conservative gate can discard genuine quiet scenes. Noisy re-encoding, vibration of a frozen image, or overlays inside a region can defeat it. Motion and appearance gates reduce this risk without proving freshness.

The training-copy guard compares normalized 8×8 grids from time-averaged regions at half-pixel offsets up to two pixels in each direction. During replay the engine rejects exact sets of region frames per view even if reordered. For approximate repeats it compares the last six burst signatures per view. Each stores hashes of calibrated frame pixels and the direction of each frame’s deviations from the burst mean on normalized 10×10 grids. Five shared frame hashes flag a loop. To detect edited or reordered copies, pair the closest patterns first, using each frame at most once. Eight pairs differing on at most 32% of the union of active bits also flag replay. These are experimental thresholds. A shared average appearance alone does not suppress fresh evidence. Keep evidence in memory until replay is complete. Private replay keys are excluded from reports and ordinary model dumps. The guard is heuristic. It can reject genuine repetitive scenes and miss crops, temporal offsets, rescaling or substantial edits. The reviewer must establish session independence. A session number alone cannot prove it. Mixed scenes, occlusion and out-of-distribution imagery can still yield confident errors. Measure unknowns and mistakes together.

## Reading the trial

[The fixture](../apps/sensing/behavior/textiles.py) uses a moving textile still life with a pouch, bead, pleat, different supports and props. A calibrated view identifies regions once. Jitter, weave, texture, blur and brightness vary. The second view is mirrored with independent variation and uses decoded PyAV frames. This tests session separation and fusion under controlled visibility. It cannot simulate real camera geometry or human behavior. No fixture parameters or image metadata enter the learner.

Sessions 1–3 provide 108 reviewed bursts per view. Sessions 41 and 87 were used during development. Session 139 was reserved after setting the initial learning rules. It is now a fixed regression example, including after changes to the freshness checks. The same generator underlies all sets. This is a software challenge, with no population inference. The report compares fused and single-view estimates with always-negative and always-unknown baselines. Each wrong or unknown window costs one. Matched timing errors exclude misses. Examine extra events, lost coverage, missed events and method confusion alongside those errors. Inspect session 87 for a false feed and session 139 for a quiet wake mistaken for sleep and a missed nap across a gap. Controls test blank, frozen, alternating, occluded and unfamiliar input. A separate regression keeps the pose and lighting fixed through 24 in-memory H.264 bursts with independent intensity noise and ±0.5 pixel vibration. It checks both still objects and a moving pleat with varying phase. The tests also move a clock over stale images, cover motion regions with stationary and vibrating stripes, swap backgrounds outside the calibrated regions, invert training labels for one cue, and check sensitivity to copied bursts. None rules out a background shortcut inside a region.

## Privacy and rollback

Use only synthetic inputs now. Any real study requires separate prior approval, specific informed consent, independent review, visible stop and deletion controls, verified upstream isolation and the [privacy gates](behavior.md#evidence-and-future-validation). No link to a live source or shared consumer is part of this API. Never route evidence to voice, Home Assistant, MQTT, captions, snapshots or shared history. No health or device actions are available.

No path, URI, checkpoint loader, training export, network interface or automatic collection is supported. The caller owns frame buffers. The fitted object keeps sensitive per-example descriptors and duplicate signatures **in process memory**. Discard it, the examples and all derived evidence at the end of a trial. Do not log or serialize them. Python cannot guarantee memory erasure or prevent swap, crash dumps, or persistence by a caller. No private data belongs in the repository or demos. End the process and revert the follow-up commit to roll back. Verify `make demo-behavior` and `make demo-voice`. No state migration is needed.
