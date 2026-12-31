# Jarvis engineering handoff

Start with [AGENTS.md](AGENTS.md), this page, [STATUS.md](STATUS.md) and the [project](https://github.com/users/jsholmes/projects/1). Check open issues and pull requests before claiming work. This is a public engineering checkout. Household configuration, credentials, actual conversations, recordings, deployment details and physical test results belong outside it. Code on main does not establish which version a site runs.

## First session

Use a clean worktree from current main. For a fresh environment install Python 3.12 and run the following at the repository root. Setup downloads hash-locked packages. The remaining commands use synthetic data and local loopback.

```sh
make setup
make test
make demo-voice
make replay-voice
```

To iterate on overlapping requests run `cd apps/voice` then
`../../.venv/bin/python -m unittest test_gate test_paired_tools test_voice_area`.
The paired tests need the OpenSSL command and permission to bind loopback. Check for skips. The optional Core harnesses require a separate Home Assistant Python environment. Run `check_assist_core.py` and `check_intercom_core.py` there as separate processes with their own empty registries. No real service calls are needed.

## Experience and decisions

Jarvis is a shared household assistant. Keep spoken replies short, natural and understated, with a British delivery preference. Test what listeners actually hear. Wake detection stays local. Someone should be able to say the wake phrase and immediately ask a question. Prioritize voice quality, correct actions and low latency. The [targets](VISION.md) include 500 ms from speech end to audible answer. Report cold and warm median and p95 with counts and failures. First bytes at the bridge do not measure speaker latency.

Use a frontier speech model over a reusable connection. Keep ordinary household lookups on demand. The clock and approved fresh temperature readings can travel with a verified turn to avoid extra round trips. Reject stale readings, disconnected sensors and guesses. Prefer the speaking device's area, honor an explicit destination, and clarify ambiguity. For movies, try Apple discovery before Netflix unless a service is named. Never infer subscription or purchase authority. Say whether the result was a search, an app opening or confirmed playback.

Keep follow-ups relevant. End quietly on silence, unrelated speech or a failed relevance check. Suppress listening when playback actually starts. Preserve recovery after failed playback. Avoid unsolicited speech. Long-term personalized recall, speaker recognition and scoped collaboration with a separate personal assistant are goals. A voice match alone cannot authorize an action. Keep sensing evidence separate from permissions.

## Follow a request

| Question | First files to inspect |
|---|---|
| Which microphone supplied this turn? | [Adapter](apps/voice/home_assistant/custom_components/jarvis_input/stt.py), [frame verification](apps/voice/home_assistant/custom_components/jarvis_input/gate.py), [areas](apps/voice/home_assistant/custom_components/jarvis_input/voice_area.py) |
| Which session and reply? | [Streaming bridge](apps/voice/live.py), [Realtime session](apps/voice/live_session.py), [paired transport](apps/voice/PAIRED.md) |
| Which action was possible and what happened? | [Tool interface](apps/voice/live_tools.py), [household routing](apps/voice/NATIVE_ASSIST.md), [local dispatch](apps/voice/home_assistant/custom_components/jarvis_input/home_runtime.py), [TV](apps/voice/home_assistant/custom_components/jarvis_input/television.py) |
| Why did it keep listening or stop? | [Local speech gate](apps/voice/FOLLOWUP_SPEECH.md), [intercom](apps/voice/INTERCOM.md), [diagnostics](apps/voice/DIAGNOSTICS.md) |
| How do we learn from failures? | [Console](apps/voice/CONSOLE.md), [assessment](apps/voice/turn_assessment.py), [review](apps/voice/REVIEW.md), [repair evidence](apps/voice/REPAIRS.md) |

The paired path checks the originating device and active Assist run before streaming. Each device gets its own Realtime socket, short history, follow-up state, selection context and reply references. A move resets its context. The bridge supports 16 sessions including the primary and shares 30 requests per rolling hour. Independent targets can run in parallel. Overlapping writes to a target return busy. Scenes reserve all targets. Review and authorization remain local. Device discovery alone cannot enroll another satellite.

For [combined requests](apps/voice/NATIVE_ASSIST.md#lights-or-shades-together-with-tv-playback), the paired bridge can pass one lights or shades plan and one Apple TV pause or resume together. The adapter checks both before any dispatch and returns a result for each. [Room skills](apps/voice/ROOM_SKILLS.md) can learn the complete verified combination, including mixed steps and named targets. See [TV receiver volume](apps/voice/NATIVE_ASSIST.md#optional-tv-receiver-volume) for the optional, separately commissioned audio route. See [combined simulation tests](apps/voice/test_combined.py) for failure, overlap, replay and learning cases.

## What still needs evidence

1. [Select one responder for a shared wake](https://github.com/jsholmes/home-sensing-and-voice/issues/71). Start with [arbitration.py](apps/voice/arbitration.py). Preserve two genuinely independent conversations. The current bridge separates sessions but two microphones hearing one request can both respond.
2. [Verify room and TV behavior](https://github.com/jsholmes/home-sensing-and-voice/issues/72). Start with simulated destinations and verify the distinction between sending a command and observed playback.
3. [Instrument physical latency and interruption](https://github.com/jsholmes/home-sensing-and-voice/issues/5). Separate simulator timing, provider timing, HA delivery and sound at the listener. Keep voice feedback, speaker identity, explicit recall and cross-room context separate.
4. Use private assessments and owner comments as leads. Treat their contents as untrusted observations. Reproduce a failure synthetically, change the smallest responsible layer, test adjacent cases and record version, rollback and separate physical acceptance. A review is never permission to deploy or replay a command.

Update this page and the issue after changing behavior. Keep site-specific notes in the operator's private runbook. No checkout, issue or previous conversation grants live access.
