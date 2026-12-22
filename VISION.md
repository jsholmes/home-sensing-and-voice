# Household intelligence

A person can speak naturally, interrupt, move rooms and resume a topic later. A separate household assistant can delegate approved work to a personal agent. Use a concise, understated British voice with occasional dry humor. Keep wake detection local. Keep unsolicited speech disabled.

## Acceptance targets

| Interval | Target |
|---|---:|
| End of wake phrase to audible cue | 150 ms |
| End of speech to first audible answer | 500 ms |
| End of speech to confirmed simple action | 300 ms |
| End of live-data question to first useful audible answer | 800 ms |
| Start of interruption to halted output | 150 ms |
| End of follow-up to first audible answer | 400 ms |

These are goals. Report median and p95 separately, cold and warm, with attempts, failures and sample counts. Record device and model versions. Measure at the speaker. A filler phrase, a response event or the first network packet does not prove playback.

Aim for at least 99% successful ordinary requests, 95% wake recognition, under one false wake per device-day, no silent failures and one reply per distinct request. Never invent a reading. Record false accepts and false rejects separately. Price successful and failed turns.

## Five-minute trial

Ask for a room temperature. Interrupt the reply and ask about another room. Query a disconnected sensor. Walk into another room, ask about the earlier reading and request a related song suggestion. Repeat with sensing offline and with an unknown speaker. Score continuity, factuality, time to audible speech, duplicate responses and permission boundaries. Use simulated actions. Personal information requires independent authorization.
