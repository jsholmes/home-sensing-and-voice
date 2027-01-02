# Engineering handoff

For Jarvis work start with the [voice engineering handoff](JARVIS.md).

Use [open issues](https://github.com/jsholmes/home-sensing-and-voice/issues?q=is%3Aissue%20is%3Aopen) for current ownership and priorities. Read [AGENTS.md](AGENTS.md) before starting. From the repository root with Python 3.12, run

```sh
make setup
make test
make demo
make evaluate
```

Setup downloads locked dependencies. After that these four targets require no account, live provider, device or recording. Allow local loopback TCP. The demos use invented data. Their scores cannot establish what anyone heard. No end-to-end acoustic target in [VISION.md](VISION.md) has been demonstrated with the benchmark yet.

Use the [release checklist](JARVIS.md#track-and-release-a-change) before staging any voice release. The voice changes in #73 and #78 include operator feedback, offline review, receiver routing and verified multi-action room shortcuts. The open shared-wake and TV acceptance gaps are tracked in #71 and #72. The [household catalog](apps/voice/HOUSEHOLD_GOALS.md) tracks capability gaps in #118. The [movie session](apps/voice/NATIVE_ASSIST.md#movie-night) in #121 uses a bounded readiness check, verified app and audio steps, and conflict-aware lighting restore. [Paired planner changes](apps/voice/NATIVE_ASSIST.md#parameters-and-authority) in #156 cover explicit setup cancellation, independent call order and verified shortcut renewal. Physical acceptance is a separate step.

## What runs together

[Apple TV discovery and title playback](apps/voice/NATIVE_ASSIST.md#video-search-and-title-playback) is opt-in on both ends. Local tests cover a simulated player and the paired connection. Physical title playback, search focus and live provider results remain separate acceptance checks.

The optional [phone intercom](apps/voice/INTERCOM.md) adds a private panel for one commissioned satellite or all enabled rooms. It uses incoming voice messages and one speech-gated response per room. Record physical acceptance privately. The software history and simulated checks are in [#39](https://github.com/jsholmes/home-sensing-and-voice/issues/39).

The [paired recovery experiment](apps/voice/DIAGNOSTICS.md) delays the playback signal until audio exists, carries bounded context through interruption and supports a separate, local 24-hour transcript when explicitly enabled. Record acoustic acceptance privately. See the software history in [#35](https://github.com/jsholmes/home-sensing-and-voice/issues/35).

The [single-satellite reference](apps/voice/REALTIME.md) connects a paired Wyoming turn to a frontier voice provider. It can request measured room temperatures and host time. The default path buffers the utterance and validated response. An optional connection can open early without uploading speech before pairing.

The separate [paired streaming experiment](apps/voice/PAIRED.md) adds early input checks in Home Assistant, progressive Wyoming output, a per-turn spoken clock and bounded session reuse. Supplying fresh room temperatures with each turn requires an explicit allowlist. Interrupted or incomplete output can leave partial audio. A cue still counts as a failed task. All deployment steps are opt-in.

The optional [paired tools extension](apps/voice/PAIRED_TOOLS.md) adds speech-gated follow-ups, on-demand light status and scoped music requests. Playback needs independent enablement on both endpoints. Test it with the offline suite before any approved physical trial.

The [household tools extension](apps/voice/NATIVE_ASSIST.md) adds room discovery, live queries, recent history with coverage checks, native Assist plans, HA admin review, timers and a shopping list. The local adapter verifies each target and keeps the full registry local. Track supervised device trials in [#33](https://github.com/jsholmes/home-sensing-and-voice/issues/33).

The [commissioning helper](apps/voice/README.md) prepares a separate local speech pipeline. The [historical Mac pilot](apps/voice/mac/README.md) is a separate text experiment. Do not assume a merged change has reached a running installation.

## Offline experiments

| Reproduce after setup | What it tests | What is still absent |
|---|---|---|
| `make demo-behavior` and `make evaluate-behavior` | [Private synthetic timeline](docs/behavior.md), simultaneous estimates, coverage and interval errors | Recognition of infants, actual sleep or feeding from camera images and consented validation |
| `.venv/bin/python -m unittest apps.sensing.test_estimate_routing` | [Fixed-view nap and wake rehearsal](docs/behavior.md#nap-and-wake-rehearsal-for-a-fixed-view), silent recovery, consent and fallback | Verified cues, phone transports and confirmation of receipt |
| `make demo-calibration` and `make demo-calibration-ui` | [Local cue learning](docs/calibration.md) and withheld textile sessions | Consented calibration, mobile subjects and real-world validation |
| `make demo-cameras` and `make check-cameras` | [Four generated previews](docs/camera-bench.md), decoder timings and recovery | Physical camera compatibility, lens skew and capture latency |
| `make demo-voice` | A synthetic round trip through the [bridge](apps/voice/REALTIME.md) | Physical playback and confirmation of the local error cue |
| `make demo-sensing` | [A private diary query](apps/sensing/README.md), uncertain transfer, explicit outage and independent facts | Live sensors, real authentication and a persistent diary |
| `.venv/bin/python apps/voice/demo_recall.py` | [Authorized summaries](apps/voice/RECALL.md), correction and deletion across sessions | Passive retention and live conversation access |
| `.venv/bin/python apps/voice/arbitration.py` | [Two microphones](docs/voice.md#offline-arbitration-replay), one simulated effect per request | Physical multiroom calibration |
| `.venv/bin/python apps/voice/speaker.py` | [Unknown-speaker handling](docs/voice.md#offline-speaker-hints) with invented scores | Enrollment, biometrics and measured accuracy |
| `.venv/bin/python apps/voice/events.py` | [Quiet hours, deduplication and acknowledgement](apps/voice/EVENTS.md) | All delivery is disabled |
| `.venv/bin/python -m unittest discover -s apps/voice -p test_handoff.py` | [Consent, cancellation and retries](apps/voice/HANDOFF.md) with a mock personal agent | Real messages and external delegation |

The [zone pilot](apps/sensing/README.md#zone-evidence-pilot) validates decoded camera metadata and renders a private display template. `make demo-zones` compares invented crossings and outages. Follow the [commissioning gates](docs/commissioning.md) before hardware trials. The [ODS decoder](docs/ods-decoder.md) processes invented byte streams for one wall-mounted profile. See the [single-link Wi-Fi pilot](apps/sensing/c5/README.md) and #152 for the C5 firmware, private receiver and guided trials. Radar and the synthetic radio rehearsal remain separate.

## Next engineering decisions

1. [#5 Streaming](https://github.com/jsholmes/home-sensing-and-voice/issues/5) — run `.venv/bin/python -m unittest discover -s apps/voice -p test_live.py -v` for the paired bridge and `.venv/bin/python apps/voice/stream_trial.py --attempts 30 --stream` for the [offline comparison](apps/voice/STREAMING.md). The next check needs matched first useful sound and interruption measurements through the physical playback queue.
2. [#6 Architecture comparison](https://github.com/jsholmes/home-sensing-and-voice/issues/6) — inspect the [matched cases](apps/voice/COMPARISON.md) with `.venv/bin/python apps/voice/comparison.py --cases`. Only the native path has an optional paid adapter. The duplex and modular paths still need equivalent trials. Compare actual costs, failures, speech timing and blind ratings before selecting a provider.
3. [#12 Hardware](https://github.com/jsholmes/home-sensing-and-voice/issues/12) — keep the stock reference. Read [recovery instructions](apps/voice/HARDWARE.md) before any opt-in test. Use the [acoustic protocol](apps/voice/BENCHMARK.md#physical-test-protocol) with consent and matched conditions. No evidence justifies buying or flashing a replacement yet.

Keep recordings, deployment details and credentials outside Git. No paid trial or physical testing is included in the quick start. For loopback fault injection run `make bench-voice`. Give the next agent the issue number, branch, commit, redacted evidence, open questions and next command.
