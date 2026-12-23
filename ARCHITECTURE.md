# Implementation map

The stock satellite detects a wake locally. Home Assistant runs the Wyoming stages below against one Python process in [realtime.py](apps/voice/realtime.py).

1. **Input** buffers 16 kHz mono audio, converts to 24 kHz and returns a random turn reference.
2. **Conversation** checks the configured device and consumes that reference. The provider receives triggered audio and can request individual facts through [a read-only lookup](apps/voice/REALTIME.md#read-only-facts). The bridge collects the full response before issuing a separate one-use reply reference.
3. **Playback** consumes that reference and returns PCM chunks. Home Assistant handles delivery to the satellite.

Only one turn runs at once. References expire in memory after 40 seconds. Plain Wyoming TCP trusts the network. A source IP and device ID cannot authenticate a human. The provider gets no action tools. Keep live access separate from development.

The opt-in [paired streaming path](apps/voice/PAIRED.md) uses the same endpoints with a separate bridge and a narrowly scoped Core input adapter. It checks individual frames against the selected Assist run, streams input while listening and allows playback before response completion. References expire after eight seconds per handoff. A single satellite can reuse a bounded conversation across wake events. This path supports a private, explicit list of fresh measurements in place of a second model pass. It requires its own playback and interruption checks.

[The synthetic sensing app](apps/sensing/README.md) serves expiring occupancy and diary views. The optional [voice client](apps/voice/diary.py) uses HTTP and the [v1 models](contracts/v1/sensing.py). Both start independently. [Design proposals](docs/architecture.md) cover future contracts. [Decision record](docs/decisions/0001-boundaries.md) explains the split. See [status](STATUS.md) for implementation gaps.
