# Person cards · synthetic benchmark v1 (#99)

Freeze this protocol before fitting. From the repository root after the standard
setup, run:

```sh
.venv/bin/python -m unittest discover -s apps/sensing -p test_person_benchmark.py -v
.venv/bin/python -m apps.sensing.person_benchmark
```

The [module](../apps/sensing/person_benchmark.py) prints deterministic JSON to
stdout. No input files, cameras, model, services or recording. This is a test of
scoring and decision logic, **not perception accuracy**. `promotion_allowed` is
always false. No dependency on a proposed capture interface or shared contract.

## Frozen units and evidence

One anonymous person at a time, one fixed boundary, one lighting condition per
session. Tick `t` is the start of second `[t,t+1)` in a complete invented review.
The independent reference lists ordered point events, at most one per tick:

- **Entry:** first inward crossing from outside to inside. Starting inside is not entry.
- **Dwell:** once per visit, three elapsed seconds after entry if still inside.
- **Exit:** outward crossing, not disappearance, inactivity or end of session.
- **Occlusion:** line of sight blocked, not a crossing or a card. The reviewer
  can know a visit continued when the predictor cannot. Keep those references.
  Unresolved *review* labels would require adjudication; don't encode them as negatives.

[Unlike the doorway trial](../apps/sensing/doorway.py), the invented observation
stream has directional cues. One symbol is available at each tick: `i` inward,
`o` outward, `+` visible inside, `.` usable but no person cue, `x` occlusion,
`?` lost track or unavailable. Cues may be wrong. The immediate baseline sees
only these symbols, never reviews. It issues on each `i`, `o` or completion of
`i+++`. Any break resets dwell; recovery alone cannot establish a new visit.

`report(sessions, predict)` accepts an offline function of observations returning
cards and optional abstained ticks. Cards name their kind, evidence tick and issue
tick. Require the same cue patterns as above, no abstention inside that evidence,
and issue no earlier than evidence. A later `o` cannot justify an earlier exit.
Delayed cards describe past events, not current presence. Invalid times reject the
run. Verify prefix invariance independently for any replacement predictor: the
scorer checks cited evidence, not hidden lookahead inside arbitrary Python.

## Matching and costs

Process cards in issue order (input order breaks ties). Match the earliest unused
same-kind reference in the session with evidence **0–2 s after** the reference
and issue **0–10 s after** it, endpoints included. No retrospective reassignment.
A hit costs zero. Every unmatched card counts once toward false cards:

| First applicable outcome | Points |
|---|---:|
| Missing required evidence: exit / other | 5 / 2 |
| Reused supported evidence or only already matched timely references | 1 |
| Evidence in tolerance but issue past deadline | 2 |
| Other false card, including early or out-of-tolerance evidence | 2 |

Additionally charge **3 per unmatched reference** and **1 per unknown second**
(union of `x`, `?` and voluntary abstentions). Thus a late card alone costs 5;
an exit asserted on track loss when an exit really happened costs 9. A supported
outward cue without matching truth is an ordinary false card. Weights are fixed
illustrative penalties, not a deployment objective. Never compare totals across
unequal horizons as if normalized.

## Holdout and field criteria

Assign whole sessions to exactly one of train, validation or test before examining
results. Give all related windows, views, replays and sessions from the same day
one group. Reject repeated session IDs and groups spanning splits. Only test is
scored; IDs and grouping must be supplied honestly. Evaluate day and night
separately, including quiet sessions. Never count frames as independent trials.

- Recall = matched / all references. Require one-sided 95% Clopper–Pearson lower
  bound ≥ 0.90. Even perfect recall needs 29 independent positives (`0.05^(1/n)`).
- False cards / covered hour excludes unknown seconds from exposure, **not**
  false cards from the numerator. Require one-sided 95% Poisson upper rate ≤ 0.1/h.
  Even zero errors needs `-ln(0.05)/0.1` ≈ 29.96 covered hours.
- Nearest-rank p95 of issue minus reference for hits ≤ 5 s. Read it alongside
  misses and late cards; this is synthetic timing, not physical delivery.
- Require zero attributable recording loss. Missing measurements are null, never
  evidence of zero. Hardware acceptance needs a separate supervised comparison
  with recording alone, checking continuity under the same load.

Bounds invert the respective count tails by bisection. Missing denominators give
null. Repeated groups, multiple references in one session or duplicate cards
within a lighting stratum flag correlation and suppress both bounds there.
Insufficiency flags mark best-case sample floors or clustering, not success.
Distinct groups cannot prove independence or a homogeneous Poisson process;
review dependence and collect independent trials before any field claim.

## Reproduce and review

Day: the visible visit yields three hits. The echoed entry adds a hit and one
duplicate (4/4, 13 covered seconds, cost 1). Night: the hidden visit loses dwell
and exit, and the quiet session has a spurious outward cue (1/3, 14 covered
seconds, two unknown seconds, cost 10). Both strata are correlated. Neither
estimates a field bound or recording loss.

For independent review, hand-score these fixtures and the [counterexamples](../apps/sensing/test_person_benchmark.py),
check the two zero-error formulas, rerun the commands and `make test`, and record
review and hardware evidence separately. No independent sign-off implied.
Rollback: remove the standalone module, test and this guide together; no runtime
configuration, stored state or migration changes.
