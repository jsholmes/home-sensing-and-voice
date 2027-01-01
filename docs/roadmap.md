# Roadmap and evaluation

See the [live engineering handoff](../STATUS.md) for current implementation status and issue dependencies.

## Start here

The [Voice PE commissioning helper](../apps/voice/README.md) covers server preparation and simulated setup checks. The [two-room arbitration simulator](voice.md#offline-arbitration-replay) uses synthetic evidence. Physical pairing and live validation are separate operator steps.

For the [optional household tools](../apps/voice/NATIVE_ASSIST.md), run synthetic targeting, coverage and approval tests first. Next verify live discovery and the selected fallback, then supervise one reversible fixture action and a follow-up that reads the new state. Measure first useful audio separately from recorded bridge timing. Keep the pilot opt-in until recovery has been verified at the device.

**Common development guidance.** Inspect the repository, its instructions and existing services. Reuse working integrations. If starting empty, implement your assigned offline milestone in a small Python project. Work with synthetic data until local capture is configured. Report the commit or changed files, commands run, test results and any assumptions. Do not infer authorization to place orders, flash hardware, record rooms or actuate the house from this brief.

| Work item | Deliverable | Completion check |
|---|---|---|
| 01 · Replay first | Event schema, synthetic fixtures, versioned inference, timeline API and a tiny viewer | A fresh checkout can replay the [nap scenario](sensing.md#sleep-diary) offline and show the expected answer. Repeated input gives identical intervals. |
| 02 · Voice in parallel | Simulate two units and connect a read-only diary intent to the mock API. Pair real satellites in the hardware trial. | One question gets one correct response, including an unknown-state response. No real lights need to change. |
| 03 · First room | Local RTSP adapter with E331 baseline, motion baseline, camera health and review UI | Empty bassinet, still awake, sleep, pickup and outage fixtures all behave differently. |
| 04 · Sensor comparisons | [Camera trial](camera-trial.md), TI ODS radar adapter, independent C5 CSI collector, second-angle and audio comparisons | Produce a report showing where each channel helps or hurts on the same recorded intervals. |
| 05 · Two rooms, then two homes | Track transfers, test voice coordination and package a reproducible local install | No duplicate nap on handoff. Unplug the WAN and confirm local operation with local sources. |
| 06 · Permanent installation | Document wiring, mounting, audio routing and hardware trials with the AV team | Preserve a Josh option while testing the custom alternative. |

**Current offline entry points** include `make test`, `make demo` and `make evaluate` after `make setup`. The demo includes the [synthetic diary](../apps/sensing/README.md) and [event preview](../apps/voice/EVENTS.md). It requires no camera, GPU, cloud key or household network. Keep contracts, adapters, inference, voice, scenarios and deployment separate. Update the README and agent instructions. Provide a dependency lock, example configuration without secrets and rollback steps. Keep the public repository limited to source, generic documentation and synthetic fixtures. Keep deployment inventories, credentials, actual floor plans, recordings and personal data in private local storage outside Git.

**Behavioral replay.** [Test the private timeline](behavior.md) with `make demo-behavior` and the paired synthetic comparison with `make evaluate-behavior`. This tests logic for items 01 and 03. Keep the real perception and transfer validation gates open.

**Local calibration.** [The textile trial](calibration.md) exercises learned image cues for item 03. Inspect estimates and failures with `make demo-calibration-ui`. Require independent review, consent, isolation and real validation before considering live inputs.

**Camera bench.** The [offline monitor](camera-bench.md) covers the decoder and recovery portion of item 03. Run `make check-cameras` to verify the synthetic baseline. Optics, concurrent physical feeds and motion inference remain open.

**Person events.** The [offline benchmark](person-benchmark.md) freezes how entry, dwell, exit and unknown time are scored before comparing detectors. Run `.venv/bin/python -m apps.sensing.person_benchmark` to check day and night examples. Field accuracy remains unmeasured.

**Zone pilot.** [Rehearse the doorway trial](commissioning.md) with `make demo-zones`. Verify event coverage and source timestamps before private commissioning. Live adapters, timing calibration and held-out comparisons remain open.

## First integration review

Run both demos separately, ask one diary question with both running, then stop each service in turn. Repeat a request with unintelligible words and a likely speaker. A speaker guess must never fill in missing commands. Include a quiet-mode test with an unavailable display. Suppress spoken fallback.

## Evaluation

**Initial pilot.** Run the offline demos first. After approval, follow the [commissioning sequence](commissioning.md) from the E331 baseline through the C120 and C246D comparisons, then test one C5 and the ODS independently. Keep two-room stock voice and optional audio trials separate. Verify that each adapter reports outages. Run the first joint diary query against replay before enabling live answers.

**Evaluation review.** Collect a small set of caregiver-reviewed transitions across day, darkness, feeding, rocking, carrier use, transfers and still wakefulness. Label earliest and latest plausible transition times, including disagreements. Reserve whole days for evaluation so adjacent video frames cannot leak into training. Keep manual review separate from ordinary use.

| Report | What to measure |
|---|---|
| Sleep and wake | Missed and false naps, false wakes per hour, median and p95 onset and wake error, time to confirmation, daily duration error, wake-window error |
| Uncertainty | Fraction unknown, duration of blind gaps, width of onset ranges and how often they contain reviewed times. Report errors alongside coverage so abstaining cannot win by itself. |
| Transfers | Incorrect merges and splits per transfer, wrong-room assignments and recovery after a gap |
| Added sensor value | Compare camera alone, radar alone, both, then each optional input. Report paired differences, episode counts, compute, dropped frames and setup effort by scenario. |
| Voice | Compare stock and modified firmware, quiet and noisy rooms, single and overlapping wakes. Record completed requests, errors by stage and response latency. |

**Decision rule.** A proposed first goal is an onset and wake estimate within five minutes of the reviewed interval for most visible naps. Report the actual proportion and sample size. Reject apparent improvements that depend on hiding difficult intervals. Keep the smallest combination that reliably improves the common errors. No accuracy claim is part of this handoff.

**Later phases.** Decide on custom hardware after reviewing failures. Repeat the winning setup at a second site with fresh calibration. Decide any permanent wiring before construction closes walls.

## Decide what to keep

1. Compare one fixed camera against two views on the same recordings. Evaluate a second room separately. Two cameras cannot provide two angles in each room simultaneously.
2. Compare vision alone with vision plus a point cloud, then add optional audio or CSI one at a time. Record hardware failures and abstentions. Use the same test days and exclude the tuning set.
3. Retain each feature only when its improvement or unique coverage merits its privacy, maintenance and compute cost. Keep experimental sensors off the critical path.
4. Compare live answers with later revisions using only information available at query time. Test at a second site without retuning first, then repeat with local calibration.

[Project overview](../README.md)
