# Realtime speaker pilot

Use Python 3.12 with wyoming==1.11.0 and websockets==16.0. From the repository root run `python -m unittest discover -s apps/voice` then `python apps/voice/realtime.py /path/to/private.json`. The ignored .env.local must contain only the dedicated OPENAI_API_KEY assignment. Never put the key in the JSON file. Example configuration with documentation addresses:

```json
{"bind":"192.0.2.10","port":10891,"ha":"192.0.2.20","device":"example-device-id","reader":"/private/example/read.py"}
```

The trusted private Python reader returns the same timestamped room JSON as the Mac pilot. It runs every 150 seconds. Keep it out of Git. The bridge sends the time, room readings and triggered audio to OpenAI. It does not log conversations. HA can cache response audio. Only use on a trusted network. Wyoming TCP is unencrypted and its address filter does not authenticate the server or speaker. Stop using the trial before the Mac leaves the network or its address changes.

Add the host and port via Wyoming, then create a separate English assistant with Jarvis Input, Jarvis Realtime and Jarvis Voice. Disable local command preference on that assistant. Assign it to one approved satellite. Check its device ID matches the private configuration. Each spoken turn uses a separate Realtime session after Home Assistant finishes recording. Random one-use references carry the audio between stages, so debug text is opaque. No text chat, continuous listening, home actions, or cross-turn memory. Audio input is capped at 20 seconds and the in-memory pilot allows 30 attempts per rolling hour. This is not a billing cap.

Rollback by selecting the former assistant on the satellite first, then removing only the trial pipeline and its Wyoming service and stopping the bridge. Keep any other Wyoming entries in place.

## When a turn fails

A descending two-note sound means the paired turn failed. Retry with a new wake when the active call ends. If the hourly cap was reached, wait for capacity. The bridge generates the cue locally and returns it through the same one-use TTS path as a complete answer. It discards partial responses. There is no second provider call.

An unused reference loses its audio after 40 seconds. The bridge remembers up to five expired IDs for another 40 seconds so a late first use can get a cue. Replays, invented IDs and unauthorized requests cannot trigger the cue. Broken connections, exhausted reference capacity, missing input and playback failures can still prevent sound. Home Assistant can cache audio independently.

Run `.venv/bin/python -m unittest discover -s apps/voice -p test_failures.py -v` for offline recovery tests. A cue counts as a failed task. A successful socket write only verifies transfer to the client. Confirm actual sound separately on an authorized satellite.
