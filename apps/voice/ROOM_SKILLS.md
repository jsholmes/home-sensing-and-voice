# Verified room skills

The paired bridge can remember a successful way to carry out a request. Every use requires a new accepted voice turn. The learning store cannot run an action in the background.

## Enable or remove

Use the matching [paired bridge](PAIRED.md), native Home Assistant adapter and [owner console](CONSOLE.md). Ship `room_skills.py` on both the bridge and console. Ship `fast_control.py` on the bridge. There are no extra packages.

With owner approval, set `learning_dir` to the same private absolute path in the relevant profiles. For example, the bridge and read-only console can use the following JSON fragment.

```json
{"learning_dir":"/var/lib/example/feedback/learning"}
```

For controls on the owner view, set its existing `feedback_dir` to the parent, such as `/var/lib/example/feedback`. Pre-create the directories under the unprivileged service account with mode 0700. Start the bridge first. No console endpoint can operate a device. Owner changes require the same per-request identity, origin, browser and request-header checks as comments. A read-only console can display skills without changing them.

When the bridge is denied access to owner feedback, keep the skill directory separate from feedback. Set `learning_socket` on the bridge and owner view to the same private runtime socket named `learning.sock`. The service must own its mode 0700 parent. Use a fresh runtime directory on each start. The bridge owns all database writes. The console sends only a pause, resume or forget preference and a fixed-length record key. On Linux set `learning_editor_unit` on the bridge to the exact owner service unit to restrict edits beyond the same-UID check. Leave it out of the read-only view. Do not relax any service filesystem protections.

Omit `learning_dir` to disable learning. Use mutually authenticated pairing, a private journal, native Assist and verified satellite areas. A matching adapter advertises room-plan version 1 only on the routed voice link. A legacy or unassigned satellite continues through normal dialogue. The bridge still uses the existing quota, follow-up decision, microphone checks and playback suppression.

For rollback remove the optional setting, restart the bridge and console services on their matching prior versions, restore the saved adapter files if necessary and run the Core configuration check before restarting Core. Leave the text archive, journal, approval settings, owner feedback and optional skill store in place unless the owner requests removal. No satellite firmware, household default, automation, access or recording change is needed.

## What Jarvis can learn

- A verified device plan can mix up to six disjoint steps with up to 24 targets. Jarvis keeps each room, action, exact fixture name if requested and explicit numeric setting. A plan can mix rooms, brightness, shade positions, fans, ungrouped Sonos and eligible small climate adjustments where the normal adapter permits them. A direct match needs positive, specific wording for each step. For example, “Turn off the desk in the study, close the landing shades and set the lounge lights to 30 percent.”
- A lights and shades plan can include one paired TV pause or resume, within the same 24-target limit. For example, “Turn off the study lights, the landing lights, and unpause the show.” Either order of independent clauses can match the same record. Skipping, negating or changing a clause requires normal dialogue. Reordering a plan preserves its owner pause setting.
- Standalone TV commands include pause, resume, opening a supported app and explicit volume requests on a commissioned audio route. A relative volume shortcut always uses the new reading. A bare “pause” or ambiguous music-versus-TV volume request stays in dialogue.
- Only supported combinations with stable registry identities and complete readbacks qualify. A saved plan cannot create new combinations in the adapter. Approvals, pending requests, grouped playback, scenes, schedule edits, wake, skipping, purchases, title searches, conditional sequences and commands that only report “sent” stay outside direct execution. A changed device, permission failure or partial readback suspends reuse. Keep a private backup of the store before upgrading. Older readers cannot decode new compound plans.
- A separately verified spatial relationship can connect the phrase “the hallway outside” to one room for lights only. `Learning.remember_hall` is a commissioning interface for a human-reviewed mapping supported by a successful one-room receipt. Do not infer floor plans from speculative room names. A room correction also suspends a dependent mapping.
- On a new or complex question, the model can call `recall_room_skills` once to inspect at most eight relevant verified methods for the authenticated origin. The result contains bounded arguments and counts. It gives no device access, current state, transcripts, identities or replay capability.

A successful model turn can teach a new skill only if a complete primary transcript matches a positive command and the paired adapter supplies a matching readback and device binding. The operator may commission a historical receipt after independently checking the registry and the owner's intended scope. Keep that step private and never rewrite the original recording or transcript. The bridge does not bulk-import historical speech.

## Ordered programs

With semantic review and media programs enabled, a model may propose two to six ordered local effects. Supported operations are light, shade and fan controls, one TV pause, resume or installed app launch, and one explicit receiver target with its original direction constraint. The adapter enforces its volume ceiling. Display power, relative adjustments, conditional steps and combined requests depending on prior dialogue stay with the agent.

A separate model must judge the entire proposal to be a complete, self-contained request. Every step must succeed. The adapter returns a digest covering the originating microphone, area, ordered commands, exact resolved devices, app or playback source and receiver route as applicable. A new wake with the same complete caption can reuse the typed program while this link is in memory. A changed clause or different order requires fresh review. The stored program alone cannot match speech.

A repeat runs through the existing preparation, permission, reservation and readback checks. The adapter compares the expected digest before the first effect. A partial execution stops at the first failure and suspends reuse. Jarvis can explain the individual outcomes without another tool call. A failed shortcut never starts the same actions again.

The bridge creates a separate program table in the private skill database. The matching console shows ordered actions and uses the same pause, resume, correction and forget controls. A prior release ignores this table. An adapter without program bindings cannot authorize a repeat.

On a link configured for semantic review, an ordinary approval to execute does not authorize a shortcut. New links require explicit self-contained decisions and matching authenticated evidence. Exact matching happens in memory. Legacy phrase matching cannot supply a missing link. This applies to supported absolute volume, speaker and thermostat settings as well as lighting and TV operations. A request relying on context must return to the model.

If the device binding or target count changes, the old wording link cannot run against the new inventory. A fresh self-contained decision and a successful, independently verified receipt for the same plan can renew the link without a restart. An ambiguous link stays blocked. Paused skills and failed verifications remain ineligible.

## On each repeat

1. Wait for pairing and the ordinary follow-up gate. Match the complete Realtime caption against the verified room's structured commands. Ignore partial or fallback captions, vague pronouns, mixed speech and ambiguous matches. The conversational path remains available.
2. Let a short opportunity for final transcription overlap the original dialogue. For a long accepted follow-up this allows up to 110 ms beyond the gate. A near-repeat within 15 minutes and 120 ms of the duration of the most recent skill can wait up to 650 ms for a caption. Duration never authorizes an action. Otherwise generate in parallel. Once audible output or a completed proposal wins, use ordinary dialogue.
3. Re-read owner controls. The same single-effect latch, paired channel and HA permissions apply. HA computes a fresh plan, checks the exact target binding and existing authorization, then reserves and verifies the operation. An expected binding is internal and cannot be supplied through the model's tool schema. No saved state is used as present state.
4. Play a short rising tone only after full readback. A labelled receipt preserves context across the discarded draft socket. On a changed target, uncertain dispatch or missing readback, suspend the skill. A failure explanation has tools disabled. Never repeat an uncertain operation. A new explicit request can revalidate the ordinary path.
5. A correction in the same conversation or 30 days without verification also requires fresh evidence. Manual pause persists across observations. Forget removes that record, measurements and its dependent relation. Later successful requests may teach it again.

## Evidence and estimates

The owner-only SQLite file `room-skills.sqlite3` (mode 0600) retains normalized operations, approved room, fixture and app names, explicit settings, opaque bindings, turn references, timing, outcome and aggregate usage numbers until forgotten. No microphone audio, raw caption, arbitrary URL, model program or secret belongs there. Existing journal and text retention rules continue independently.

Time to action measures the interval from input end to the outbound adapter call. Compare each successful direct use with the first confirmed ordinary turn. The console also shows the median repeat, counts and recent results. A negative saving is possible. Keep device completion, first audio and listener-perceived latency separate.

An avoided generation is counted only when the bridge never started an answer request. A discarded draft may have incurred costs. Speech transcription, follow-up classification and review can still run. Token and dollar estimates use the original successful answer rounds as a proxy. Numeric [Realtime usage](https://developers.openai.com/api/docs/guides/voice-latency-cost?voice-api=realtime) is priced in memory using [standard rates](https://developers.openai.com/api/docs/pricing) for the exact supported model. The console omits dollar estimates without complete modality and cache counts. Recheck rates before using estimates for budgeting.

## Offline checks

Run `make test`, `make demo-voice` and `make replay-voice` from the root. The suite covers simultaneous authenticated satellites, denied or ambiguous captions, late recognition, stale identities, partially confirmed writes, corrections, permissions and private owner controls. Run `node apps/voice/check_console.cjs` with Playwright to check five viewport sizes. Run `check_assist_core.py` and `check_intercom_core.py` in a separate Core process on an empty registry. These checks cannot verify a physical microphone, TV or light.
