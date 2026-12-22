# Finding the delay before the first answer

Run the following from the repository root after setup. All three paths use a fake peer. No key, microphone, Home Assistant connection or live provider is involved.

```sh
.venv/bin/python apps/voice/stream_trial.py --attempts 30 --stream
.venv/bin/python apps/voice/benchmark.py replay artifacts/trial-preconnect.jsonl
```

The first command replaces the corresponding `artifacts/trial-*.jsonl` traces. The optional `--stream` flag adds the direct preview and the stop experiment. Inspect the server rows in the [v1 report](BENCHMARK.md). There are no acoustic timestamps.

| Path | What happens during input | What reaches the client |
|---|---|---|
| Buffered, default | Collect six input packets, check the paired device, then open the provider socket | A complete validated answer via three Wyoming stages |
| Preconnect | Start one empty session on the first packet. Submit audio only after the pairing check | The same validated answer through Wyoming |
| Direct preview | Overlap setup with capture, append each available packet to a fake peer | The first provisional delta goes to an in-memory test buffer. This skips Wyoming and has no speaker or tool calls |

## Interpretation

Each simulated request uses 120 ms of input. The peer takes 40 ms to open, sends four unique 20 ms packets spaced 20 ms apart, then signals completion 20 ms later. Only byte-exact results count. These are scripted delays. The gap between buffered and preconnected paths tests how much of the setup cost can overlap capture. The direct preview shows what remains to be gained if the endpoint can accept incremental audio. The first turn starts a fresh harness. Each turn uses a fresh provider connection in all three cases. Warm does not mean the provider retained a conversation.

The stop experiment interrupts a separate direct preview just after the first delta. It clears pending bytes, requests [response cancellation](https://developers.openai.com/api/docs/guides/realtime-conversations/#interruption-and-truncation) and waits for the fake session to close. A failed stop aborts the test. The reported monotonic interval includes local cancellation and shutdown. It cannot measure time until sound stops in a room. The stock path does not yet expose a matching stop signal.

## Compatibility and rollback

- [Home Assistant's Wyoming STT client](https://github.com/home-assistant/core/blob/dev/homeassistant/components/wyoming/stt.py) sends a language and audio chunks. The [conversation client](https://github.com/home-assistant/core/blob/dev/homeassistant/components/wyoming/conversation.py) supplies device context afterward. Check the installed version before relying on these upstream details. Sending speech to a provider during stock capture would bypass the current device check.
- The [Wyoming TTS client](https://github.com/home-assistant/core/blob/dev/homeassistant/components/wyoming/tts.py) has a whole-WAV path and a streaming path. The bridge currently issues one complete reply reference and supports ordinary synthesis. Early provider bytes cannot establish which bytes Home Assistant, the player and the satellite actually buffer. Unconfirmed audio may contain a tool preamble or an incomplete answer. Only the fake preview consumes it.
- During an approved trial only, set `"preconnect": true` in the private bridge config and restart that process. Omit it or set it to false and restart to roll back. Deploy the matching realtime.py, facts.py and turn.py together. Keep the previous assistant available. No satellite, firmware or HA configuration change is required for this switch.
- This option starts an authenticated provider connection when the configured host sends the first audio chunk, even if the device is later rejected. It sends generic session settings only until pairing passes. It allows at most one standby and 30 preconnection attempts per rolling hour in this process. A standby waits up to 25 seconds after setup. There is no background reconnect. A missing standby uses the ordinary path. A failed submitted request gets the local cue and is never retried automatically. The existing 30-turn limit still applies. Neither guard enforces a monetary budget.

## Still needed

Use the [consented physical protocol](BENCHMARK.md#physical-test-protocol) for baseline and opt-in trials with matching hardware, answers and cold/warm conditions. Record first useful sound, failures and speech stopping on one acoustic clock. Preserve unsuccessful interruptions. Validate cancellation all the way through the playback queue before considering a live preview. Do not count the synthetic stop as evidence of device barge-in.

For a matched physical hardware trial, read the [recovery and comparison guide](HARDWARE.md) first.
