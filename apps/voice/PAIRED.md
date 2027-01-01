# Streaming with a paired satellite

This guide starts with one local-wake ESPHome satellite. See [Jarvis](../../JARVIS.md) for concurrent device handling and [native Assist](NATIVE_ASSIST.md) for enrollment. Its baseline is read-only. The separate [paired tools option](PAIRED_TOOLS.md) enables on-demand light status, music and short follow-up windows. It uses the existing Home Assistant conversation and playback engines. The [buffered reference](REALTIME.md) stays available. No firmware change is required.

## What moves when

1. After a local wake, the input adapter checks the configured satellite, service endpoint and active Assist run. It verifies each yielded frame against Core's temporary device capture queue. A competing capture, a different pipeline or an ambiguous run stops capture. It never takes over another queue.
2. The bridge accepts the configured Home Assistant source. A matching device and satellite can send audio to the provider while you speak. With stock STT and no early identity, audio stays local until conversation pairing. A mismatched identity is rejected.
3. Home Assistant still ends the utterance. The conversation service presents the one-use input reference and both identifiers. The bridge commits the verified input and supplies a fresh spoken clock for every turn.
4. By default the player can claim its separate reference before the answer exists. With deferred playback, the first audio frame or an error cue releases the reference. The bridge continues to stream PCM to Wyoming. Home Assistant and the speaker may add buffering.
5. A new paired wake during a claimed reply cancels pending work and clears queued PCM. Deferred playback also allows interruption while waiting for the first frame. A disconnect or failed turn discards the model socket. Optional text recovery carries relevant history into the next session. Audio already delivered downstream can still play. A surviving stream can end with a local cue after a partial reply. Count that as a failure.

The pilot trusts a private LAN. Plain Wyoming traffic is unencrypted. Network and device checks do not establish a person's identity. The provider receives triggered audio, even if a later conversation claim fails. No speaker enrollment, action tools or continuous microphone feed are enabled by default. Anyone at this satellite could ask about an earlier turn. Avoid personal or sensitive questions. Home Assistant and the provider have their own data retention behavior.

## Reproduce offline

From the repository root run `make setup` once with Python 3.12. Then run the following without a provider account or hardware.

```sh
make test
make demo-voice
.venv/bin/python -m unittest discover -s apps/voice -p test_live.py -v
.venv/bin/python -m unittest discover -s apps/voice -p test_gate.py -v
.venv/bin/python -m unittest discover -s apps/voice -p test_prompt_context.py -v
```

The loopback tests hold back the end of input, provider completion and socket close separately. They verify byte delivery while each gate is held, both playback protocols, one-use claims, failures after partial replies, overlapping requests, interruption and idle expiry. The gate tests inject equal but separately allocated frames and competing captures. The prompt tests cover stale, future, malformed, disconnected and ambiguous readings. These tests do not load Home Assistant Core or measure audible delay.

## Enable an authorized trial

1. Confirm the fallback assistant works. Record the current assistant, wake word, end-of-speech setting, default pipeline, exposure rules and original Jarvis engines. Preserve the previous launcher and private configuration. Check the site, network, operator consent and provider budget.
2. Start from a working [Wyoming pilot](REALTIME.md) with one enabled ESPHome satellite. This adapter expects the existing `stt.jarvis_input`, `conversation.jarvis_realtime` and `tts.jarvis_voice` on one Wyoming entry with local command preference off. A second eligible satellite or ambiguous pipeline stops setup.
3. Save an external, private JSON configuration. All addresses and identifiers here are fictitious documentation examples. Supply your own private configuration and audited reader. The process reads a dedicated key from the working directory's private `.env.local` as described in the reference guide. Keep credentials out of the config. Use matching revisions of `live.py`, `fast_control.py`, `room_skills.py`, `turn_storage.py`, `live_session.py`, `live_tools.py`, `home_tools.py`, `room_program.py`, `public_lookup.py`, `music_catalog.py`, `video_catalog.py`, `turn.py`, `facts.py`, `diagnostics.py`, `voice_level.py` and `realtime.py`.

```json
{
  "bind": "192.0.2.10",
  "port": 12000,
  "ha": "192.0.2.20",
  "device": "example-device-id",
  "satellite": "assist_satellite.example",
  "reader": "/example/dummy_reader.py",
  "streaming": true,
  "stage_timings": false,
  "idle_seconds": 600,
  "context_rooms": []
}
```

4. Stop only the verified previous bridge while it is idle. Run `.venv/bin/python -B -u apps/voice/live.py /path/to/private.json`. Check the correct interface and port. Reload only the Jarvis Wyoming entry so it sees support for streaming synthesis.
5. Review and install the [jarvis_input directory](home_assistant/custom_components/jarvis_input) under `/config/custom_components/`. It depends on private Assist runtime details checked against Core 2026.12.3, including the run registry and synchronous capture of each yielded bytes object. Verify compatibility again on upgrades. Check the configuration and load the component during an approved Core restart if required.
6. Under Devices & services, add **Jarvis Paired Input** and confirm the exact satellite shown. In the separate Jarvis assistant change only speech-to-text to **Jarvis Paired Input**. Keep the local fallback, wake word and default intact. Verify that the adapter itself is unexposed. The editor may explicitly save the existing default voice.
7. Try the time twice and ask a measured room question. Check correct, concise answers and reuse. Test a follow-up after a new local wake. Optionally compare Default and Aggressive finished-speaking detection on this satellite. Restore Default if natural pauses cut off questions.

## Context and limits

The selected model is `gpt-realtime-2.1` with minimal reasoning and `marin`. Each wake requires a new verified turn. Successful turns reuse one connection until idle expiry (default ten minutes) or a 45-minute session limit checked between turns. Closing the process clears the bridge session. Context is shared within that conversation. There is no durable recall here.

By default a room question can invoke one read-only tool round. An explicitly approved list such as `"context_rooms": ["Fixture A", "Fixture E"]` switches temperature questions to a single response, independent of any paired tools. It sends the labels and fresh Fahrenheit values of just those rooms on **every paired turn**, including unrelated questions. Rooms outside that list are unavailable in this mode. The bridge filters at response creation, omitting future, ambiguous, disconnected, invalid and ten-minute-old readings. No timestamps, source identifiers or full sensor records enter this projection. Disable by removing the list and restarting the bridge. Earlier spoken answers can remain in the current model conversation until it closes.

The bridge limits input to 20 seconds, permits one capture at a time, expires unclaimed references after eight seconds per handoff and admits up to 30 provider turns per rolling hour per process. A restart resets that limit. These controls do not enforce a dollar budget.

### Read local snapshots on the paired input

To avoid a remote shell or periodic reader on the bridge, opt in at both ends. Install the matching adapter including `room_readings.py`. In its private policy, set `"room_readings": {"folder":"samples","files":{"Fixture A":"example"}}`. This reads `/media/samples/example.json` inside Home Assistant. Only give the adapter a trusted local folder of small, regularly updated files. Each file contains the Unix time in seconds in `t`, Fahrenheit number in `v` and boolean `connected`. Use a short slug for the folder and each filename stem. Missing or unsafe files are skipped. No discovery is performed.

Set `"paired_room_readings": true` and `"context_rooms": ["Fixture A"]` in the bridge configuration along with the paired TLS directory. Remove the old `reader`. Both sides must approve each exact label. The input reads on the first admitted audio frame over the authenticated channel. The bridge rechecks freshness and keeps this snapshot for one turn. It does not substitute the last value if a file becomes unavailable.

For a host move, keep the old service available while checking discovery and TLS from Home Assistant. Use a stable local name or reserved address, limit the listener to Home Assistant and keep both paired entries and the private policy consistent. Preserve the satellite, pipeline, service identifiers and default selection. Test with a synthetic request before switching. Use an independent service account and owner-only directories for secrets and journals. Carry the original expiry timestamps forward. Check discovery, TLS, the console and a spoken follow-up after switching. To revert, restore the prior adapter, policy, host settings and bridge configuration together. Reconcile any newer journal entries before switching writers.

## Slow tools and interruption recovery

For a satellite that starts a playback deadline upon receiving its reply reference, enable `"defer_playback": true` in the private bridge config. The conversation socket waits for the first PCM frame or failure cue. Input and later output still stream. The eight-second handoff timer starts when the reference is offered. The first frame has a separate 22-second limit within the 26-second paired tool window. A disconnected conversation client or a new verified input cancels pending work. Playback during an actual interruption depends on the device and its buffers.

The [private debugging guide](DIAGNOSTICS.md) covers optional text recovery after a socket change, asynchronous transcription, tool logs and deletion. Include `diagnostics.py` in the release alongside the other bridge modules even when logging is disabled.

For [proactive turn assessment](REVIEW.md), also include `turn_assessment.py` and `review_turns.py`. It requires explicit configuration, a private text journal and the authenticated paired channel.

## Read the timings

Enable `stage_timings` for a private trial. Each JSON line uses the bridge's monotonic clock relative to the end of received input. Negative values are expected. Compare with the [reference timing definitions](STREAMING.md#finding-the-slow-stage-on-the-stock-path).

| Evidence | Interpretation |
|---|---|
| `path=stream`, negative `first_upload` | Audio left the bridge while capture was still underway |
| `path=paired_buffer` | No early identity was available. Check the active speech engine |
| `reused=true` | The provider socket survived from a previous turn |
| `first_write < validated` | The bridge started writing before provider completion |
| `preamble` then `after_lookup_delta` | The first audio could be filler. Measure the answer after the tool as well |
| `interrupted`, `partial_with_cue`, `aborted`, `cue_written` | Investigate incomplete playback and record the failed task |

Wake detection, the user's last spoken syllable, endpointing, network delivery to the device and audible onset are outside this clock. Use the [physical protocol](BENCHMARK.md#physical-test-protocol) for the actual end-of-speech to first useful sound target. Measure interruptions through the physical speaker separately.

## Roll back

Select the previously working local assistant on the satellite first. Restore its original end-of-speech setting and confirm a spoken reply. Return the Jarvis assistant to its original input. Stop only this pilot's listener, restore the matching reference launcher and configuration, then reload its dedicated Wyoming entry. Verify the fallback before reassigning the satellite. Remove the new integration only after confirming nothing uses it. Retire its files at an authorized maintenance window. Leave other services, exposures and automations untouched.
