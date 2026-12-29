# Home sensing and voice

For Jarvis work start with the [voice engineering handoff](JARVIS.md).

A local-first design for a multiroom voice assistant and a sensing service that can explain what it observed, when it lost sight of an event and how much uncertainty remains.

**Start here** · [Agent guide](AGENTS.md) · [Current status](STATUS.md) · [Vision and targets](VISION.md) · [Implementation map](ARCHITECTURE.md) · [Ready tasks](https://github.com/jsholmes/home-sensing-and-voice/issues?q=is%3Aissue%20is%3Aopen%20label%3Aready)

## Run locally

Use Python 3.12, pip and Make. Setup downloads hash-locked packages. Tests and the simulated audio round trip use loopback only.

```sh
make setup
make test
make demo
make evaluate
```

Run individual examples from the [handoff](STATUS.md#offline-experiments). Evaluation uses invented traces for all three voice architectures. [The joint demo](apps/sensing/README.md) replays a synthetic room transfer and a sensor outage through a read-only local API. It never contacts live sensors.

For uv, use `uv venv --python 3.12` and `uv pip sync --require-hashes requirements.lock` instead of make setup. The [speaker bridge](apps/voice/REALTIME.md) is experimental. The [local commissioning helper](apps/voice/README.md) is separate. The [voice benchmark](apps/voice/BENCHMARK.md) explains the report from `make replay-voice`. Read the [known limitations](STATUS.md) before using hardware.

Run `make demo-behavior` to generate the [offline behavioral replay](docs/behavior.md) as a local HTML file. `make evaluate-behavior` scores withheld synthetic scenes. The default adapter gives only image diagnostics for ordinary decoded frames.

Run `make demo-calibration-ui` to inspect the synthetic estimates and failures. Run `make demo-calibration` to [learn cue classifiers](docs/calibration.md) from generated example bursts, then score new synthetic sessions. The separate in-memory API defaults off.

Run `make demo-cameras` for the [four-view camera bench](docs/camera-bench.md). `make check-cameras` rehearses recovery and exits. Both use synthetic inputs.

Run `make demo-zones` for the [offline doorway trial and commissioning guide](docs/commissioning.md). The camera, radar and Wi-Fi examples use invented signals.

## What should work first?

| Scenario | Expected result |
|---|---|
| Two microphones hear “dim the lights” | One simulated action and one reply in the intended room. If the room is unclear, ask. |
| A caregiver carries a sleeping baby between rooms | The diary preserves a gap in coverage and proposes one nap if the evidence supports continuity. |
| Someone asks “How long has the baby been asleep?” | Give a range, flag an uncertain transfer and optionally reply on a silent display. If evidence is stale, say when it was last reliable. |

The intended design allows both applications to run independently. Voice can operate lights when sensing is offline. The diary works with both voice units muted. Voice reads a small set of time-limited observations through a local API. Sensing has no authority to control devices.

## Design and experiments

- [Roadmap and evaluation](docs/roadmap.md) — first demos, acceptance tests and how to measure the value of another sensor.
- [Architecture](docs/architecture.md) — proposed interfaces, timing, storage and privacy boundaries.
- [Voice](docs/voice.md) — two-room trials, duplicate requests, local speech, speaker attribution and permanent installation.
- [Sensing](docs/sensing.md) — sleep and wake intervals, camera placement, radar, Wi-Fi CSI, depth and future household applications.
- [Hardware](docs/hardware.md) — minimum equipment by experiment, optional purchases and alternatives.
- [Camera trial](docs/camera-trial.md) — three cameras, up to four lens views, local streaming checks and matched comparisons.
- [Contributor instructions](AGENTS.md) — where to start and what stays private.

Use synthetic examples in public. Keep recordings, floor plans, credentials and household configurations outside Git. The sleep diary estimates behavior only. It cannot assess breathing or safety or replace supervision.
