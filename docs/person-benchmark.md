# Score entry, dwell and exit offline

This is the frozen protocol for the first person-event benchmark (#99).
The scorer uses invented observations and independent reference labels.
It evaluates decisions. Camera accuracy and hardware acceptance remain open.

After `make setup`, run both commands from the repository root.

```sh
.venv/bin/python -m unittest discover -s apps/sensing -p test_person_benchmark.py -v
.venv/bin/python -m apps.sensing.person_benchmark
```

The [module](../apps/sensing/person_benchmark.py) prints deterministic JSON.
It uses no cameras, recordings, trained models, input files or services.
`promotion_allowed` is always false.

## Label a visit

A session covers one anonymous person, a fixed boundary and a single lighting
condition. Tick `t` begins second `[t, t+1)`. A reviewer records the following
events in time order with at most one event per tick.

| Event | Reference rule |
|---|---|
| Entry | The person crosses into the area. Starting inside gives no entry. |
| Dwell | The person stays inside for three seconds after entry. Count this once per visit. |
| Exit | The person crosses out. Disappearance or inactivity alone gives no exit. |

**Occlusion** means the view is blocked. A reviewer may know that a visit
continued during occlusion. Retain those events for scoring. Resolve disputed
reference labels before scoring instead of treating them as negatives.

Crossings alternate. An initial exit implies the person started inside, with
no invented entry or dwell. After entry at `e`, dwell is due at `e+3` if the
session still covers that tick and the person has yet to exit. An exit exactly
at `e+3` takes precedence. Ending a session during a visit creates no implied
exit, future dwell or extra matching time. Invalid histories fail validation.

## Predict from observations

The predictor sees one cue each second. The cues can be wrong.

| Cue | Meaning |
|---|---|
| `i` or `o` | Inward or outward crossing |
| `+` | Person visible inside |
| `.` | Usable view without a person cue |
| `x` or `?` | Occlusion or lost observation |

The baseline issues an entry for each `i`, an exit for each `o` and a dwell
at the end of each `i+++`. A gap resets the dwell timer. Seeing the person
again does not establish a new visit.

`report(sessions, predict)` takes an offline function of observations that returns
cards and optional abstained ticks. Each card specifies its kind, evidence tick
and issue tick. It needs the same cue pattern as the baseline, no unknown tick
within its evidence and an issue time at or after the evidence. A later `o`
cannot justify an earlier exit. Delayed cards describe past events. Invalid
times reject the run. Check each candidate separately for lookahead by
replaying prefixes. The scorer can verify the cited evidence only.

## Match cards and count errors

Process cards by issue time, then evidence time, then kind alphabetically.
Match the earliest unused same-kind reference in the session with evidence
**0–2 s after** the reference and issue **0–10 s after** it, endpoints included.
Keep earlier matches fixed. Each hit costs zero. Count every unmatched card
once as false, using the first applicable row.

| Outcome | Points |
|---|---:|
| Exit without required evidence | 5 |
| Other card without required evidence | 2 |
| Reused evidence or only already matched timely references | 1 |
| Evidence in tolerance but issue past deadline | 2 |
| Other false card, including early or out-of-tolerance evidence | 2 |

Add **3 per missed reference** and **1 per unknown second**. Unknown time is
the union of `x`, `?` and voluntary abstentions. A late card that leaves one
miss costs 5. Reporting an exit at a one-second track loss with a missed exit
reference costs 9. A supported outward cue with no matching reference costs 2.
The weights are illustrative. Compare totals only over the same sessions.

## Separate holdouts

Assign whole sessions to train, validation or test before examining results.
Give related windows, views, replays and sessions from the same day a common
group. IDs must be nonempty and free of whitespace. Repeated session IDs and
groups spanning splits fail validation. Analysts supply the actual grouping.
Score test only, including quiet sessions, with separate day and night reports.

## Interpret provisional field targets

- **Recall.** Each kind in each lighting condition needs a one-sided 95%
  Clopper–Pearson lower bound of at least 0.90. Each group may contribute
  one opportunity per kind. One visit can supply an entry, dwell and exit.
  If any group repeats a kind, withhold that kind's bound while retaining
  every hit and miss for descriptive recall. An absent kind has null recall
  and bound. Even perfect recall needs 29 independent positives because
  its lower limit is `0.05^(1/n)`. One underpowered kind makes the whole
  lighting condition insufficient. Pooled recall and precision are descriptive.
- **False cards.** Divide all false cards by covered hours, excluding unknown
  seconds only from the denominator. The one-sided 95% Poisson upper rate
  should be at most 0.1/h. Even zero errors requires `-ln(0.05)/0.1`, about
  29.96 hours. As a conservative protocol choice, require **30 distinct
  groups with covered time per lighting condition** for a rate bound. Withhold
  the bound for a repeated group, any duplicate, or multiple false cards in
  any one group. Additional quiet hours cannot erase a cluster.
  Inspect `largest_covered_share`, the fraction of observed time in the
  longest group. A value near 1 means a single group dominates the sample
  even when many other groups have short observations.
- **Latency.** The nearest-rank 95th percentile of issue minus reference for
  hits should be at most 5 s. Inspect the breakdown by kind as well as the
  pooled value. A fast majority can hide slow exits. Read both alongside
  misses and late cards. This measures simulated timing only.
- **Recording.** Require zero attributable recording loss. Unknown measurements
  stay null. Field acceptance requires a separately approved comparison
  with recording alone under the same load.

The scorer inverts count tails by bisection. Missing denominators give null.
`correlated` flags repeated groups, duplicates, clustered false cards or multiple
references in one session. Cross-kind dependence alone allows separate kind
bounds. The intervals apply individually. They offer no joint 95% guarantee.
Distinct IDs cannot prove independence or homogeneous Poisson arrivals.
Insufficiency flags indicate missing sample size or blocked inference. A
well-sampled result can still fail a target. With one false card in 30
independent one-hour groups the upper bound exceeds 0.1/h.

## Check the answer

| Lighting | Expected baseline | Covered time | Cost |
|---|---|---:|---:|
| Day | 4 of 4 events, one duplicate entry | 13 s | 0 + 1 |
| Night | 1 of 3 events, missed dwell and exit, one spurious outward cue | 14 s plus 2 s unknown | 8 + 2 |

Both sets are correlated. Day entry repeats within one group. The remaining
kinds have one opportunity apiece per lighting condition. Both sets lack
sufficient trials, exposure and recording-loss measurements.

For independent review, hand-score these examples and the
[counterexamples](../apps/sensing/test_person_benchmark.py), check both
zero-error formulas, rerun the commands above and run `make test`.
Record field evidence separately. To roll back, revert the module, test,
guide and roadmap link together. No running service or stored data changes.
