# Engineering handoff

Start with [ready issues](https://github.com/jsholmes/home-sensing-and-voice/issues?q=is%3Aissue%20is%3Aopen%20label%3Aready). Priority order is P0, P1, P2. GitHub Issues holds current ownership and progress.

## Current baseline

- [Commissioning](apps/voice/README.md) prepares local speech on compatible Home Assistant OS systems. Its tests simulate Supervisor. Installation and physical pairing are separate.
- [Realtime](apps/voice/REALTIME.md) supports a single satellite. A synthetic question returned audio. A physical trial hit busy and incomplete responses with silent error playback. The bridge now returns a local failure cue on recoverable errors. Physical playback and end-to-end timing still need verification.
- [Mac pilot](apps/voice/mac/README.md) is an optional historical text prototype. The active voice direction uses frontier providers. The synthetic Mac fixture never needs a household account.
- The [voice benchmark](apps/voice/BENCHMARK.md) reports on synthetic traces and on a loopback run with a fake provider. No physical run has been made with it, so no VISION.md target has been measured at the speaker.
- [Read-only lookups](apps/voice/REALTIME.md#read-only-facts) replace the whole-room prompt. [Optional preconnection](apps/voice/STREAMING.md) preserves paired upload. Provisional streaming is confined to a fake test sink.
- The [memory example](apps/voice/RECALL.md) and [two-room simulator](docs/voice.md#offline-arbitration-replay) run separately. Neither is connected to live conversations or devices. Speaker identity, delegation, sensing and unsolicited speech remain off.

## First independent changes

1. [#3](https://github.com/jsholmes/home-sensing-and-voice/issues/3) See test_failures.py for paired error recovery. Count a failure cue as a failed task even when audio is heard.
2. [#4](https://github.com/jsholmes/home-sensing-and-voice/issues/4) See the [benchmark guide](apps/voice/BENCHMARK.md) for the trace format, replay command and physical protocol. Reuse them for #5, #6 and #12. The physical run is still to be done.
3. [#8](https://github.com/jsholmes/home-sensing-and-voice/issues/8) Test model tool selection and spoken fidelity during an authorized trial. Offline tests check fact statuses and exact room resolution.

## Backlog at bootstrap

- P0 [#3 Prevent silent failures on incomplete, busy and failed turns](https://github.com/jsholmes/home-sensing-and-voice/issues/3)
- P0 [#4 Build a repeatable acoustic latency and reliability harness](https://github.com/jsholmes/home-sensing-and-voice/issues/4)
- P0 [#5 Stream input and first audio, support cancellation and interruption](https://github.com/jsholmes/home-sensing-and-voice/issues/5) after #4
- P0 [#6 Benchmark frontier voice architectures on matched conversations](https://github.com/jsholmes/home-sensing-and-voice/issues/6) after #4
- P1 [#7 Implement durable conversation recall with scoped memory](https://github.com/jsholmes/home-sensing-and-voice/issues/7)
- P1 [#8 Expose trusted household facts through typed read-only tools](https://github.com/jsholmes/home-sensing-and-voice/issues/8)
- P1 [#9 Evaluate speaker identification with an unknown-speaker outcome](https://github.com/jsholmes/home-sensing-and-voice/issues/9)
- P1 [#10 Arbitrate multiple satellites before any action or reply](https://github.com/jsholmes/home-sensing-and-voice/issues/10)
- P1 [#11 Define a permissioned handoff to a separate personal agent](https://github.com/jsholmes/home-sensing-and-voice/issues/11) after #7
- P1 [#12 Evaluate stock firmware limits and alternate satellite hardware](https://github.com/jsholmes/home-sensing-and-voice/issues/12) after #4
- P2 [#13 Connect the sensing diary to voice through an expiring context contract](https://github.com/jsholmes/home-sensing-and-voice/issues/13) after #8
- P2 [#14 Design proactive event handling with delivery disabled](https://github.com/jsholmes/home-sensing-and-voice/issues/14) after #8

Tests require loopback TCP. No API key, credentials, microphones or deploy access are needed. Record fresh evidence on the issue before handing off. Do not infer physical readiness from CI.
