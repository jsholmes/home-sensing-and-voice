# Realtime speaker pilot

This page describes the buffered reference. The separate [paired streaming pilot](PAIRED.md) keeps a bounded conversation, checks each input frame and begins playback during generation.

Use Python 3.12 with wyoming==1.11.0 and websockets==16.0. From the repository root run `python -m unittest discover -s apps/voice` then `python apps/voice/realtime.py /path/to/private.json`. The ignored .env.local must contain only the dedicated OPENAI_API_KEY assignment. Never put the key in the JSON file. Example configuration with documentation addresses:

```json
{"bind":"192.0.2.10","port":10891,"ha":"192.0.2.20","device":"example-device-id","reader":"/private/example/read.py"}
```

The trusted private Python reader returns the same timestamped room JSON as the Mac pilot. It runs every 150 seconds. Keep it out of Git. The bridge sends triggered audio to OpenAI. The provider can request the host time and individual room readings through a read-only tool. It does not log conversations. HA can cache response audio. Only use on a trusted network. Wyoming TCP is unencrypted and its address filter does not authenticate the server or speaker. Stop using the trial before the Mac leaves the network or its address changes.

Add the host and port via Wyoming, then create a separate English assistant with Jarvis Input, Jarvis Realtime and Jarvis Voice. Disable local command preference on that assistant. Assign it to one approved satellite. Check its device ID matches the private configuration. Each spoken turn uses a separate Realtime session after Home Assistant finishes recording. Random one-use references carry the audio between stages, so debug text is opaque. No text chat, continuous listening, home actions, or cross-turn memory. Audio input is capped at 20 seconds and the in-memory pilot allows 30 attempts per rolling hour. This is not a billing cap.

Rollback by selecting the former assistant on the satellite first, then removing only the trial pipeline and its Wyoming service and stopping the bridge. Keep any other Wyoming entries in place.

## When a turn fails

A descending two-note sound means the paired turn failed. Retry with a new wake when the active call ends. If the hourly cap was reached, wait for capacity. The bridge generates the cue locally and returns it through the same one-use TTS path as a complete answer. It discards partial responses. There is no second provider call.

An unused reference loses its audio after 40 seconds. The bridge remembers up to five expired IDs for another 40 seconds so a late first use can get a cue. Replays, invented IDs and unauthorized requests cannot trigger the cue. Broken connections, exhausted reference capacity, missing input and playback failures can still prevent sound. Home Assistant can cache audio independently.

Run `.venv/bin/python -m unittest discover -s apps/voice -p test_failures.py -v` for offline recovery tests. A cue counts as a failed task. A successful socket write only verifies transfer to the client. Confirm actual sound separately on an authorized satellite.

## Read-only facts

The private reader defines the room allowlist. Only include rooms approved for this pilot. Each reading contains a Unix timestamp in seconds and a measured temperature in Fahrenheit. A null value or explicit false connection flag means disconnected. An optional source must be a short non-identifying label.

```json
{"Demo Studio":{"t":1800000000,"v":71,"source":"demo_probe","units":"F"}}
```

The bridge does not include the room inventory in session instructions. It supplies [lookup_fact](facts.py) through [Realtime function calling](https://developers.openai.com/api/docs/guides/realtime-conversations/#function-calling). The provider chooses whether to call it. It can request up to four readings in a single round. A query can still name any allowed room, so keep sensitive data out of the reader. There is no command or personal data tool.

| Query | Output |
|---|---|
| `{"kind":"temperature","room":"demo studio"}` | Fresh measured value, source, timestamp and F units |
| `{"kind":"local_time"}` | Spoken hour and minute from the bridge clock. The internal record retains the timestamp and offset. |
| Unclear or unavailable reading | Null value and a specific status such as ambiguous, missing, disconnected, invalid or stale |
| Other operations or extra fields | Unsupported, no action |

Room matching ignores case, repeated whitespace and hyphens. There is no partial or neighboring-room match. The reader cache clears on a failed poll. Values expire at 600 seconds and future readings are invalid. Clock location follows the host, so check its time zone before deployment.

The bridge discards any tool preamble and requests one final answer with tool choice disabled. The existing 18-second provider deadline covers both responses. Check spoken accuracy and the extra network round trip in an authorized trial. Offline tests check the tool boundary and provider frames. They cannot guarantee that a model chooses the right tool or says the returned value correctly.

## Connection timing

The default path opens the provider session after the paired conversation arrives. See [the streaming experiment](STREAMING.md) for a disabled-by-default preconnection option, an offline synthetic preview, hardware limits and rollback. Deploy realtime.py, facts.py and turn.py from the same revision.

For optional measurements of pairing, setup, lookup and playback handoff, see [bridge stage timings](STREAMING.md#finding-the-slow-stage-on-the-stock-path). They are off by default.
