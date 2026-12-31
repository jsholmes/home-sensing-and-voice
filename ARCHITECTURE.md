# Implementation map

## Buffered reference

The stock satellite detects a wake locally. Home Assistant runs the Wyoming stages below against one Python process in [realtime.py](apps/voice/realtime.py).

1. **Input** buffers 16 kHz mono audio, converts to 24 kHz and returns a random turn reference.
2. **Conversation** checks the configured device and consumes that reference. The provider receives triggered audio and can request individual facts through [a read-only lookup](apps/voice/REALTIME.md#read-only-facts). The bridge collects the full response before issuing a separate one-use reply reference.
3. **Playback** consumes that reference and returns PCM chunks. Home Assistant handles delivery to the satellite.

This reference serves one turn at a time. References expire in memory after 40 seconds. Plain Wyoming TCP trusts the network. A source IP and device ID cannot authenticate a human. The provider gets no action tools. Keep live access separate from development.

## Paired Jarvis path

See [JARVIS.md](JARVIS.md) for the current handoff. The [streaming bridge](apps/voice/live.py) accepts concurrent authenticated satellite streams. The [input adapter](apps/voice/home_assistant/custom_components/jarvis_input/stt.py) verifies the microphone, area and active pipeline. Each source has independent response queues, model context and follow-up state. Short-lived one-use references join the separate Wyoming stages. The [household extension](apps/voice/NATIVE_ASSIST.md) validates tool targets locally and reserves conflicting writes.

## Sensing

The [camera bench](docs/camera-bench.md) runs one supervised video decoder per view. A loopback dashboard serves short-lived previews and bounded metadata. Synthetic mode is the default. Private RTSP requires separate opt-in. No frames or measurements enter the diary or voice.

The [behavioral replay](docs/behavior.md) consumes short decoded bursts in memory. The original demo derives semantic cues from a mechanical simulation. Independent rules fuse two aligned views and build a static, synthetic-only review file. No shared service, v1 schema, voice client, camera bench, home automation or network input participates.

The [fixed-view rehearsal](docs/behavior.md#nap-and-wake-rehearsal-for-a-fixed-view) separates causal estimates from delivery policy. Synthetic observations can emit a single transition, which the caller can route through an in-memory callback. The first confirmed observation after a reset stays silent. No channel is enabled by default.

The [calibration experiment](docs/calibration.md) fits per-view classifiers in memory and feeds observations into that same private temporal engine. It takes reviewed examples separately from unlabeled queries. Its textile trial has no deployment path.

The separate [zone display](apps/sensing/README.md#zone-evidence-pilot) checks source timestamps, camera health and event completeness. Its private example payload has no path into the diary, authorization or device control. The [doorway scorer](docs/commissioning.md) consumes synthetic transitions independently.

[The synthetic sensing app](apps/sensing/README.md) serves expiring occupancy and diary views. The optional [voice client](apps/voice/diary.py) uses HTTP and the [v1 models](contracts/v1/sensing.py). Both start independently. [Design proposals](docs/architecture.md) cover future contracts. [Decision record](docs/decisions/0001-boundaries.md) explains the split. See [status](STATUS.md) for implementation gaps.
