# Voice

**Goal.** Match the daily convenience of Josh.ai in two rooms, then decide whether to commission purpose-built hardware. First answer “Which room heard me?” Next ask “Who spoke?” Treat understanding the words as a separate problem.

### Prove the control path first

Use one satellite and a fake light. Inspect [Assist pipeline events](https://developers.home-assistant.io/docs/voice/pipelines/) and traces for the actual device identifier, area, timing and transcript. Check whether an action and a spoken reply can each be suppressed before dispatch. A pipeline event observed after execution is too late. Route test requests to a mock command handler until this boundary is verified.

Add the second satellite. Start with each one separately to measure ordinary wake and recognition errors. Then enable both and count duplicate wakes, duplicate actions and duplicate replies separately. Grouping by time alone risks combining two speakers. Use an utterance-level decision before generating one shared action ID. Independent request IDs alone cannot deduplicate separate microphones. Test retries with a relative command like “turn it up” and simultaneous distinct commands in different rooms.

### Offline arbitration replay

Run `.venv/bin/python apps/voice/arbitration.py` after setup. [The simulator](../apps/voice/arbitration.py) replays two microphones detecting the same request at different gains and a second person speaking at the same time. Three detections produce two fake light changes and two reply decisions. Replaying the batch produces neither.

- Each batch covers the full 400 ms decision window on one aligned synthetic clock. Compare a normalized eight-bin energy pattern and up to 80 ms onset skew. Never group by arrival or command text alone. Later arrivals can win on quality. Drop late input.
- Pick one reply microphone. Ask once without acting if relative steps or explicit targets disagree, if the best quality is below 50 of 100, or if an inferred room leads another room by fewer than 15 points. An explicit known room takes precedence over an inferred room.
- Keep capture IDs, decisions and fake light changes together in one SQLite transaction. Reuse the site and capture epoch when retrying after a process restart. Change the epoch when the source clock resets. The simulator records decisions only. It cannot guarantee physical delivery.

All timings and quality thresholds are hypotheses. Matching energy contours can collide and real echoes can alter them. An identical simultaneous pair can be indistinguishable. Do not connect this grouping rule to actuators. The batch window may exceed the simple-action target. Benchmark a streaming implementation before choosing it. Tests include two speakers making the same command, ambiguous rooms, reordered detections, a room change, persistent retries and a failed write.

### Two-room experiment with reference hardware

For an existing Home Assistant OS installation, use the [server setup helper](../apps/voice/README.md) before onboarding. Retain the preferred pipeline and review shared Assist exposure before testing microphones.

1. Put one Voice PE in the kitchen and the other in the living room. Give each an explicit site, Home Assistant area and stable device ID. Record position relative to speakers, hard surfaces and doorways. Verify power, hardware mute, network and firmware versions. Start with a shared stock wake word.
2. Use [Home Assistant Assist with local speech](https://www.home-assistant.io/voice_control/voice_remote_local_assistant). Start with on-device wake detection, local Whisper for free speech or Speech-to-Phrase for fixed commands, and Piper for replies. Each PE has two mics, XMOS processing, an ESP32-S3, a speaker and 3.5 mm output. Start with its own speaker. Verify which signals the stock integration really exposes before designing around direction, raw channels or wake scores.
3. Route simple commands through deterministic intents. Send ambiguous questions to an optional local model via typed, allowlisted tools. Initially expose only simulated room lights, timers and read-only diary queries. Verify the actual result before saying a command succeeded. Support “turn that down” only when one relevant player is clear. Add a shared display, calendar queries, explicit announcements and [follow-up conversations](https://www.home-assistant.io/actions/assist_satellite.start_conversation/) later.
4. Coordinate overlapping wakes **before** dispatch. Prototype a 400 ms grouping window, tune with recordings, and consider available wake confidence, speech quality and room evidence. First arrival is a baseline, not a distance measurement. Verify that stock software allows interception before running both against real actuators. Otherwise use a custom conversation agent or satellite firmware. Review [Tater's arbitration work](https://github.com/TaterTotterson/Tater-Home-Assistant-Satellites). Use one request ID and persist an idempotency key. Drop retries, preserve distinct utterances, and ask when the room is ambiguous.
5. Test adults and children, near and far, doorway, HVAC, music, TV dialogue, overlapping voices, interruption and follow-ups after walking between rooms. Log wake misses, false wakes per hour, incorrect room, duplicate actions, successful tasks and median/p95 time to first audible response. Repeat the same script on a Josh demo. Measure errors at the wake, transcription, routing and execution stages separately.

### Bringing sensing into the conversation

Proposed `GET /v1/context?site=demo&room=kitchen&at=…` returns only timestamped facts needed for the request, each with source, quality and expiry. Start with anonymous occupancy, recently active zones and quiet mode. Later add opt-in speaker candidates. Default to an empty candidate list. The sensing app never calls actuators. The voice app owns reply policy and an authenticated Home Assistant boundary.

| Situation | Expected behavior |
|---|---|
| Clear “dim the lights,” speaker unknown, room clear | Apply the allowed room command once. No personal identity required. |
| Speech unclear, likely speaker visible | Ask them to repeat. Identity cannot reconstruct missing words. |
| Two people visible and TV speaking | Check whether mouth movement aligns with local speech if consented. Abstain when sources conflict. Do not treat TV dialogue as a request. |
| “Read my calendar,” two people nearby | Confirm the account through a trusted personal device. Offer a private reply. |
| Sensing timeout or stale result | Use satellite area and ordinary voice controls. Say the diary is unavailable rather than guessing. |

**Speaker attribution experiment.** With consent, compare audio-only identification, room-only priors and fused evidence. Pair the utterance time with anonymous person tracks, recent doorway transitions, visible speaking activity, optional voice embeddings and nearby opt-in BLE or UWB tags. A watch left on a table, a silent bystander or a visitor must be test cases. Score wrong-person assignments, correct assignments and abstentions separately on held-out days. Keep identity optional. Never use an inferred speaker as authorization for locks, purchases or private information.

### Offline speaker hints

Run `.venv/bin/python apps/voice/speaker.py` after setup. [The replay](../apps/voice/speaker.py) begins with invented scores. Eight examples deliberately include an impostor accepted as known, a known speaker rejected and a known speaker mistaken for another. Report false accepts against unknown attempts, abstentions against known attempts and wrong known assignments separately. The measured time covers only the score decision. Real identification accuracy, model cost and end-to-end latency are unknown.

An optional async source can run alongside an ordinary response. It must support cancellation and keep blocking inference off the event loop. A hint must finish inside the 80 ms trial budget and before the answer. Ambiguity, an unavailable source, unapproved labels and timeouts yield no candidate. The 0.90 threshold and 0.15 margin are test settings. Calibrate on held-out speakers before any live use.

The roster accepts only explicitly opted-in labels per site. No audio, voiceprints or enrollments are saved. Live enrollment requires separate informed consent and revocation controls, and is unavailable here. A hint cannot grant access, control equipment or authorize a message. [Private recall](../apps/voice/RECALL.md) separately requires trusted authentication and private output.

### Can the same Voice PE also sense Wi-Fi motion?

Try this only after establishing stock voice performance. Keep one unit untouched. Save a known-good [firmware](https://github.com/esphome/home-assistant-voice-pe) and recovery procedure. Check the firmware pin and available resources before attempting a custom ESPHome build with [ESPectre](https://esphome.io/components/espectre/) on the other. Verify the recovery path before flashing. The S3 supports 2.4 GHz CSI. Simultaneous voice and CSI on this device remains unverified. [Radio changes](https://espectre.dev/guides/esphome/) can reduce throughput.

Compare stock, custom without CSI, and custom with CSI in matching positions, then swap positions. Measure packet loss, disconnects, heap, resets, wake misses, dropped audio, latency and movement detections during playback. If voice worsens, revert and keep separate C5 nodes. Hardware mic mute must remain effective. Provide an independent visible sensing-off control because Wi-Fi motion detection can continue with microphones muted.

### Permanent installation decision

Preserve Cat6 home runs, PoE capacity, accessible service space and a known playback reference from the audio system for echo cancellation. Coordinate endpoints before walls close. Compare microphone positions away from HVAC and loudspeakers. Keep speaker routing and microphone pickup independently replaceable.

[Josh Nano installation](https://josh.ai/setup/nano) is the starting point for verifying Core, Ethernet and the current cutout template. Verify full cavity depth, PoE adapter clearance and faceplate fit with a sample. [Josh's FAQ](https://josh.ai/faq/) is worth checking for current partner integration options. Ask the integrator whether supported local beamformed audio or command export exists. A speaker feedback output does not establish microphone access. Preserve the hardware mute. Do not assume reuse or cancel Josh until the noisy-room comparison succeeds. If the PEs fall short, trial a [four-mic XVF3800](https://wiki.seeedstudio.com/respeaker_xvf3800_faq/) before designing smaller hardware. A wider grille may improve array geometry.

### Target a complete local loop

Benchmark during WAN loss, including speech synthesis and wake detection. Test a conversation that moves between rooms and a quiet-mode display outage. Start with explicit requests. Add proactive prompts only with opt-in schedules, quiet hours and a dismiss control. Keep basic controls independent of speaker identity, external models and sensing. Evaluate the commercial alternative using the same rooms and script before committing to permanent hardware.

[Project overview](../README.md)
