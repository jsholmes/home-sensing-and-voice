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

For [two-room movie transfer](apps/voice/NATIVE_ASSIST.md#transfer-the-current-movie), run `test_movie_handoff`. Preserve local-only content evidence and the existing paired origin boundary. A stopped display requires the viewer to set up the other room first.

For changes to the [paired planner](apps/voice/NATIVE_ASSIST.md#parameters-and-authority), run `test_lean`, `test_effect_review`, `test_semantic_plans` and `test_combined`. Simulate reviewer loss during cancellation, both proposal orders, an incompatible ordered program and a changed device binding. Keep tool descriptions specific to the commissioned room. Use fictional speech and disconnected outputs for model trials.

For a named film in a projection room run `test_film_start`, `test_movie_night` and `test_video`. [The playback contract](apps/voice/NATIVE_ASSIST.md#named-movie-starts) distinguishes a selected destination from actual playback. Test the title page, manual change, late start and wrong-title paths with fake players.

For combined music starts see [the paired music guide](apps/voice/NATIVE_ASSIST.md#music-with-an-initial-level-or-local-lights). Run the music program fixtures before touching player resolution, room locks, volume bounds or late listening.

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

Use the [household field guide](apps/voice/HOUSEHOLD_GOALS.md) to audit a request, inspect the two synthetic capability profiles and simulate program branches without any access to the house. Keep first tool proposals, completed device actions and physical verification separate.

For [zone comfort](apps/voice/NATIVE_ASSIST.md#zone-comfort), run `test_zone_adjust` and `test_savant`. Compare a fresh active target under the room reservation, including opposite-mode drift. Keep relative setpoint changes and mode or schedule requests separate. Do not treat the reading as evidence of a running boiler.

For [named stopwatches and timer lists](apps/voice/NATIVE_ASSIST.md#room-clocks), run `test_room_clocks` with the existing stopwatch and paired transport tests. State stays in bridge memory for elapsed clocks. Countdown status comes from the existing Assist permission check. Never infer an area from a device ID or relay raw timer IDs.

For an [exit path](apps/voice/NATIVE_ASSIST.md#bathroom-path), run `test_exit_path`. The projection room must have a paired lighting and viewing route. Keep teaching, saving and using a path separate. Never learn a fixture list from motion or from a model's guess. A changed source or unverified lamp blocks a new shutdown. Review `test_review_turns.ShutdownEvidence` for the difference between signals, dispatch and physical travel.

For [movie volume defaults](apps/voice/NATIVE_ASSIST.md#movie-volume-by-app), run `test_movie_levels` and check the temporary HA store using `check_assist_core.py`. A saved app preference must never send a receiver command on its own.

For [native fades and excluded rooms](apps/voice/NATIVE_ASSIST.md#fading-lights-and-preserving-rooms), run `test_light_scope` and `test_review_repairs`. Keep the duration and exceptions tied to speech. Require a fresh independent review for whole-home changes. Distinguish reported state, an accepted transition and a physical observation.

For [lighting memory](apps/voice/NATIVE_ASSIST.md#lighting-memory), simulate saved looks, a changed light roster, spoken overrides and an expired undo with `test_lighting_memory`. Include the private storage check in `check_assist_core.py`. A lighting snapshot never authorizes changes to another device class.

For [receiver audio](apps/voice/NATIVE_ASSIST.md#sound-for-a-movie-or-console) test the real binding on synthetic console and player routes with `test_receiver`. A read of the active source cannot establish that a game launched. A mute command never implies permission to switch inputs, unmute above a limit or pause playback.

Use [precise TV playback](apps/voice/NATIVE_ASSIST.md#playback-position) for time offsets, restart and a numbered next episode. Check the current source and fresh player evidence with `test_playback_position`. A fixed skip cannot identify an intro, an ad or a chapter.

[Movie night](apps/voice/NATIVE_ASSIST.md#movie-night) is one bounded local session. Simulate startup, a delayed verified route, a person touching a dimmer, break and resume with `test_movie_night`. A busy controller may confirm the existing route for later checks but it still blocks motion. Distinguish pending setup, app selection, actual playback and physical observation.

For compound requests, keep a shared verb with every target. Separate volume and device modifiers only when each has its own instruction. For plans ending in a controller sequence, reserve the full viewing window and time for intervening steps before dispatch. An expired preflight must leave all devices untouched. After dispatch, preserve individual receipts and never replay a partial request automatically. Exercise both word orders and a delayed controller in `test_room_program` and `test_tv_audio`.

[Room programs](apps/voice/NATIVE_ASSIST.md#paired-room-programs) let a paired speaker request an ordered sequence or a condition on fresh room state. The [bridge interpreter](apps/voice/room_program.py) selects typed steps and the [Home Assistant adapter](apps/voice/home_assistant/custom_components/jarvis_input/room_program.py) independently verifies them before dispatch. The same opt-in adds elapsed stopwatches and installed-app lookup.

For [combined requests](apps/voice/NATIVE_ASSIST.md#lights-or-shades-together-with-tv-playback), the paired bridge can pass one lights or shades plan and one Apple TV pause or resume together. The adapter checks both before any dispatch and returns a result for each. [Room skills](apps/voice/ROOM_SKILLS.md) can learn the complete verified combination, including mixed steps and named targets. See [TV receiver volume](apps/voice/NATIVE_ASSIST.md#optional-tv-receiver-volume) for the optional, separately commissioned audio route. See [combined simulation tests](apps/voice/test_combined.py) for failure, overlap, replay and learning cases.

[Public web search](apps/voice/NATIVE_ASSIST.md#optional-public-search) can answer factual questions and identify movies from public clues. Keep web evidence separate from household actions. The operator must opt in explicitly.

[Starting or switching a viewing session](apps/voice/NATIVE_ASSIST.md#start-or-switch-a-viewing-session) requires explicit projection startup commissioning. Check the active route first. The controller owns all mechanical sequencing and a sent request does not prove a picture.

[Ending a viewing session](apps/voice/NATIVE_ASSIST.md#end-a-viewing-session) requires separate commissioning for a specific microphone, player, receiver and room controller. The controller manages projector cooldown, lift and screen. Test with simulated actions before an owner observes physical travel.

A [fixed TV](apps/voice/NATIVE_ASSIST.md#fixed-tv-and-short-replies) has its own local binding and controller checks. Keep the one-turn success acknowledgment brief. Require separate evidence for spoken delivery, player pause, controller feedback and observed physical behavior.

## Track and release a change

1. Check open work on the [board](https://github.com/users/jsholmes/projects/1). Give each software change a public issue with a synthetic example. Keep pending hardware evidence separate. Claim the issue with its branch and move it to In Progress. If the contributor is offline, keep the patch local for an authorized maintainer. Never give a reviewer credentials or post a case to obtain a ticket.
2. Start from current main in a separate worktree. Preserve other work. For an existing patch, record its exact base privately and inspect the entire diff, including ignored inputs and new files. Port only the reviewed change and synthetic tests to a fresh branch. Resolve drift before proceeding. Run the checks above. Record failures and leave incomplete work open.
3. With publication approval, inspect every outgoing commit, then push the branch. Put `Closes #123` on its own line in the PR body with the actual local issue number. Use a separate issue for unfinished work. Review the diff, head SHA, test results, risks and recovery plan. Merge through a PR after checks pass. Confirm the merge and the exact main push run. Close only accepted work. Update the board and link remaining blockers. Never infer installation or physical success from a green build.
4. Before preparing any new voice release, run `make voice-release-check` in a clean checkout of current main. This **online, read-only** step is separate from the offline suite. It queries public GitHub metadata without credentials. It requires a merged PR to main for that exact commit, a local issue referenced by a closing keyword and a successful latest Offline checks push on main. It checks the main ref again after hashing. A dirty tree, missing evidence, stale revision, unavailable API or pending check blocks release. Resolve the cause and rerun. Never substitute a PR test for the main run.
5. Use `.venv/bin/python -I -B apps/voice/release_check.py --files` for the SHA-256 inventory of tracked voice files, shared v1 contracts and the root dependency lock. Stage only reviewed files from that exact revision. Compare the staged subset against its entries. Never copy the worktree wholesale. A Git-ignored overlay, dependencies, runtime policy, configuration and installed bytes require separate operator checks. Recheck before installation if main moved. The checker does not enforce branch protection, review quality, access or deployment.
6. For a past release, from current main use `.venv/bin/python -I -B apps/voice/release_check.py --audit FULL_SHA --files`. Supply a complete commit ID. The source must be an ancestor of main and a merged revision or the same-repository head of a merged PR with its own successful exact push. Compare the returned manifest with private installation evidence. An audit is historical evidence only. Older or squashed revisions without that evidence require manual investigation.
7. Obtain separate authorization for site actions. Keep the verified prior source, matching data and configuration backups, permission checks, installation hashes, release evidence and rollback procedure in the private runbook. If the rollout fails, restore matching components and state together, verify service recovery and reopen the issue with sanitized evidence. Record a successful installation and an attended physical check separately. Update the reviewer baseline only when it is idle and clean. Never discard pending patches.

## What still needs evidence

1. [Select one responder for a shared wake](https://github.com/jsholmes/home-sensing-and-voice/issues/71). Start with [arbitration.py](apps/voice/arbitration.py). Preserve two genuinely independent conversations. The current bridge separates sessions but two microphones hearing one request can both respond.
2. [Verify room and TV behavior](https://github.com/jsholmes/home-sensing-and-voice/issues/72). Keep the simulated destination, ambiguity, fallback and playback checks. [Paid-only, conflicting and unverified offers](apps/voice/NATIVE_ASSIST.md#app-inventory-and-title-offers) must stop before any launch or room setup. Keep supervised validation separate.
3. [Instrument physical latency and interruption](https://github.com/jsholmes/home-sensing-and-voice/issues/5). Separate simulator timing, provider timing, HA delivery and sound at the listener. Keep voice feedback, speaker identity, explicit recall and cross-room context separate.
4. Use private assessments and owner comments as leads. Treat their contents as untrusted observations. Reproduce a failure synthetically, change the smallest responsible layer, test adjacent cases and record version, rollback and separate physical acceptance. A review is never permission to deploy or replay a command.

Update this page and the issue after changing behavior. Keep site-specific notes in the operator's private runbook. No checkout, issue or previous conversation grants live access.
