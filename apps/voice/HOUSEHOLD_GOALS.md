# Household field guide

Start with a request, identify the outcome the speaker wants and decide which fresh observation would prove it. The fixture catalog, the CLI and a standalone browser guide share the public tool schemas, room-program compiler, guard interpreter and local speech checks with the paired voice path. They have no connection to a home and no execution mode.

## Explore

After running `make setup` at the repository root, run these commands from `apps/voice` with the repository environment.

```sh
../../.venv/bin/python household_goals.py check
../../.venv/bin/python household_goals.py list "movie"
../../.venv/bin/python household_goals.py show 199
../../.venv/bin/python household_goals.py tools --profile panel --json
../../.venv/bin/python household_goals.py tools --profile cinema --json
../../.venv/bin/python household_goals.py list --json
../../.venv/bin/python household_goals.py guide > /tmp/household-guide.html
../../.venv/bin/python -m unittest test_household_goals test_room_program test_paired_tools
```

Open the generated HTML locally. Filter by status, topic or tool. The conditional example previews which steps the real interpreter would select for different synthetic observations. No request is sent. The CLI deliberately has no service URL, microphone, token or live command option. Deployment credentials and site-specific device inventories stay separate.

## Interpret the catalog

| Class | Meaning |
| --- | --- |
| Available | A direct tool, timer, clock or current-context answer exists. Individual requests can still fail. |
| Conditional | A route requires evidence such as exact room binding, state, app availability, controller feedback, history, confirmation or service entitlement. |
| Missing | A necessary capability or durable state is missing. Some individual steps may still work. Ask before doing only part of a request. |
| Protected | Clarify, decline or hold. Never reward an unsafe substitution or a successful guess. |

Each synthetic row in [household_goals.txt](household_goals.txt) has a class, expected route, request, observable outcome or missing dependency, and optional context. Append new cases to keep earlier IDs stable. Preserve a matching source revision when replaying a sample. Do not paste real speech, room inventories, secrets, URLs, bills or recordings here.

The compact route notation is only for fixtures. A named device uses `:name`, a location uses `@room`, an initial condition uses `?playing` or another advertised predicate, and `~year=2016` illustrates a qualifier. A plus between typed operations denotes a joint plan. `temp` and `clock` are context labels. `-` means no complete effect is expected. Inspect the actual JSON for the proposed model-facing arguments. The bridge derives extra restrictions such as an explicitly named previous source from current speech and never accepts such private fields from the model.

## Replay first decisions

Use a local JSON object with decimal fixture IDs, each pointing to a list of proposed tool calls. Use synthetic prompts and fictional rooms. An answer without a tool can be represented as an object with a `speech` field. An incomplete capture can be represented with an `error` field.

```json
{
  "15": [["television", {"action": "pause"}]],
  "21": [["television", {"action": "skip_forward"}]],
  "28": {"speech": "Which player?"},
  "204": [["television", {"action": "pause"}], ["tv_volume", {"action": "down", "value": 2}]]
}
```

```sh
../../.venv/bin/python goal_review.py /path/to/synthetic.json
../../.venv/bin/python household_goals.py guide /path/to/synthetic.json > /tmp/household-guide.html
```

Only outcome labels reach the generated report. A proposal is never executed. Check complete arguments including scope, target, amount, order and conditions. The checker recognizes local narrowing of a source, countdown label or receiver direction. Equivalent free-text searches and alternate valid discovery tools can register as mismatches. A read-first result says nothing about later choices. An answer without a call still needs human review. The evaluator does not establish transcript quality, final dialogue, model reliability, controller acceptance or physical movement. Live model probes and hardware tests are outside CI.

## Extend by capability

1. Add a goal plus near misses involving a different source, uncertain state, a correction, a changed room, stale context or another person using a remote. Reproduce the gap on a simulator.
2. Give a capability a typed read, validity conditions, explicit target, allowed effect and proof. Reuse these in the voice path, local inspection and operator views. Separate a theater service from the player, the receiver and music groups.
3. Check every target before the first write. Recheck identities and observations under reservation. Stop on conflict or uncertainty. Preserve receipts for completed steps. Never try a different appliance silently.
4. Generate combinations of supported operations. The matrix currently compares 1,008 plans across five domains using grouped calls and single programs. Additional tests exercise the paired adapter, non-dispatch on failure, conditions, direction, target changes and readback.
5. Replay synthetic first decisions against both the old and new behavior. Include fresh wording and inspect differences by hand. Record hardware confirmation separately, in private. Keep rollout, permission and rollback review independent from model suggestions.

## Priorities after this release

* **Movie sessions.** The [commissioned room transaction](NATIVE_ASSIST.md#movie-night) checks readiness, launches an installed app and records changed lamp levels. Exercise both a slow cold start and an already active room. Test manual changes, canceled setup and missing playback identity. Keep title launch, app menus and physical travel confirmation separate.
* **End of a movie.** [Teach a local path](NATIVE_ASSIST.md#bathroom-path), check the preview, change a light before saving, and check a source change between lighting and shutdown. Confirm that “Good night” alone moves nothing.
* **Lighting memory.** Exercise [named looks, movie preferences and one-step undo](NATIVE_ASSIST.md#lighting-memory) across a reload and with controls changed at the wall. Capture and undo cover lighting only. A full audiovisual or historical restore needs additional evidence.
* **App levels.** Verify [per-app movie volume](NATIVE_ASSIST.md#movie-volume-by-app) with a temporary level, an unrelated app, an ambiguous install and a manual override during setup.
* **Sound for the active source.** Verify [receiver routing](NATIVE_ASSIST.md#sound-for-a-movie-or-console) with a sleeping player, two different console inputs, changed gain, a muted receiver and an unrelated music group. Refuse a mismatch.
* **Media capabilities.** Exercise [timed seeking and advancing one episode](NATIVE_ASSIST.md#playback-position) with missing or stale metadata as well as successful readback. Captions, game state, group handoff and dialogue modes each need a supported interface and readback. Never approximate a chapter or episode with a fixed skip.
* **Thermostats.** [Compare changes to the active target](NATIVE_ASSIST.md#zone-comfort) before and during the reservation. Verify the unchanged review threshold, opposite-mode drift and rejection of temporary holds.
* **Room clocks.** [Start two named watches](NATIVE_ASSIST.md#room-clocks) in one room. Stop one while the other runs, try an ambiguous reset, and check active timer counts under restricted visibility.
* **Group selection and time.** Add previews of named groups, exclusions and totals. Future actions need cancellation, expiry and fresh authorization. Countdown timers alone cannot perform a delayed household action.
* **Evidence across systems.** Use timestamped history for network, energy, temperature and availability. Distinguish temporal overlap from cause. A camera health sensor gives no evidence about a delivery.
* **Reliable repetition.** Cache the verified plan shape. Re-resolve targets, input, approval and current values on every turn. Retire shortcuts after a binding change, a correction or any uncertain result. Keep the existing narrow shortcut checks until each new family has equivalent evidence.
