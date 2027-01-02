# Household tools for the paired satellite

For Met.no, the registry entry and its configuration establish the forecast provider. Only an entry tracking the configured home can receive a local area label. The optional adapter policy field `weather_area` accepts a short operator-approved town label and the latitude and longitude of a **public town centre** as decimal degrees. Omit this field unless the coarse label may accompany a forecast in voice context. The label is withheld beyond 10 km, for other providers or when the configuration is incomplete. Coordinates stay in Home Assistant. Treat the forecast as an estimate. See [Home Assistant's Met.no integration](https://www.home-assistant.io/integrations/met/).

For a refused grouped pause or stop, or an uncertain result on those operations, the bridge can use one remaining paired call for a read-only playback check. It uses the original target, discards titles and never repeats the write. The check is limited to 800 ms. A grouped refusal sends no transport command to the speakers. A later status proves only what Home Assistant reported at that time.

This extension to [paired tools](PAIRED_TOOLS.md) gives the realtime model a small vocabulary. The adapter in Home Assistant owns discovery, targeting, actuation and verification. The model gets the requested answer and sends back ordinary words such as room names. Credentials, HA entity IDs, unfiltered attributes, the full Assist prompt and service catalogs stay at the site.

## Try it

| Ask | How it works |
|---|---|
| “Which lights are still on?” then “How about in here?” | Fresh room totals, individual fixture details on a scoped query. |
| “Which rooms have lights on but haven't had any occupancy for 30 minutes?” | Combines current lights with same-room recorder history. A gap or missing baseline is reported separately. Quiet sensors cannot establish that a room is empty. |
| “What changed in the studio in the past hour?” | Select a category such as lights or occupancy. The adapter returns bounded state changes. Ask a clarifying question for ambiguous topics. |
| “How is the house doing?” | Summarizes equipment states, missing data, explicit alerts, connectivity and weather. This is a snapshot, with no continuous anomaly detection. |
| “What would you dim in this room?” | Preview plans return targets and approval requirements with no effects. |
| “Dim the studio lights to 30 percent and turn on the fan.” | Resolve both steps first, apply them once, check each target. Fixed-output lights remain unchanged and appear as skipped. |
| “What’s playing?” or “Set the studio speaker to 20 percent.” | Existing playback tools and new volume, mute and grouping operations use the configured speaker map. |
| “Set a two-minute tea timer.” then “How long is left?” | Uses the paired device's timer API. No delayed commands. |
| “What’s on the shopping list?” | Uses the single exposed shopping list. Adding an item or marking it complete is supported. The tool cannot order anything. |

## Data path

1. The satellite wake word and follow-up speech detection stay local. [Rolling follow-ups](PAIRED_TOOLS.md#optional-voice-and-continuing-conversation) also use a provider relevance check before tool access. The adapter verifies the pipeline, microphone, satellite, frames and mutually authenticated turn socket. An ordinary Wyoming client cannot request a house action.
2. A paired turn carries the clock and any previously approved, fresh temperatures. All other live data is requested on demand. A compact fixed schema replaces full registry uploads. The model can still retain tool results during the bounded session, including shopping items and room labels. Anyone audible to the mic can use enabled capabilities and may hear responses.
3. The bridge exposes `home_status`, `home_history`, `home_control`, `timer`, `shopping`, `music` and optional TV tools. The model has at most three tool rounds and the link accepts up to five requests per turn. Each turn permits one write plan. Normally that plan comes from a single model call. A device plan can express up to six non-overlapping steps. No generic service, template, URL, entity, device ID or approval input exists.
4. The adapter builds an on-demand graph of supported entities. Room aliases are operator-supplied. It rejects unknown or ambiguous targets, disabled entries, mismatched device classes and unavailable controls. Control steps require an explicit room, including `here` or `all`. Keep keypad indicators separate from switches and water equipment separate from ordinary window shades.
5. Before an effect, the adapter validates every step, checks the service and rechecks the resolved plan. The [Home Assistant Assist API](https://developers.home-assistant.io/docs/core/llm/) handles eligible intents only when its own target resolver yields exactly the requested device set. Other supported actions use predefined HA services pinned to the resolved entity IDs. A failure after dispatch blocks retries. The admin LLM API is never exposed.
6. Home Assistant state feedback distinguishes a confirmed change, a partial result, a request sent without confirmation and an unknown outcome. Scene activation proves only that a request was sent. A shade may still be moving. Within a device plan, commands run in order. An independent TV action can run concurrently. Check the result for each target before making another request.

For a single local room light group switched on or off in one tool round, the bridge requests a short, fixed reply when the bound receipt confirms every target. It reports the state shown by Home Assistant. This cannot establish visible light or explain a hardware fault. Partial results and combined commands keep their individual explanations.

### Lights or shades together with TV playback

“Turn off the study lights and resume the lounge TV” is one request. A paired, area-aware adapter advertising `combined_control_version` 1 can accept exactly one `home_control` and one `television` proposal in the same response. Do any reads first. Only room lights (on, off, brightness), shades (open, close, position) and pause or resume on an active, paired Apple TV qualify. The limit is 24 targets including the TV. Conditions, ordered routines, whole-house changes and actions requiring separate approval are outside this path.

The bridge checks both schemas and sends one private `combined_control` request. Home Assistant resolves both sides, reserves the targets together and rechecks them after discovery. A failed preflight sends neither command. After dispatch, one side can succeed while the other times out. The bridge returns separate receipts and never retries an uncertain action. A failed resume leaves follow-ups available. A verified local resume suppresses the microphone for playback even if a light failed. Rejected write batches consume this turn’s write opportunity on a combined-capable connection. For a verified pause or resume the model and reviewer receive the observed playback state separately from any earlier read. A pause cannot establish a full stop or power-off. Ask before substituting it for either. The journal keeps the two calls distinct. The reviewer can distinguish a pre-dispatch refusal from missing feedback.

Run `test_combined.py` and `test_paired_tools.py` for synthetic bridge and paired transport cases. Run `check_assist_core.py` with the matching adapter in an isolated Core process for Assist resolution against fictional devices. Upgrade the bridge first, then the adapter. To roll back, restore the previous adapter files, check and restart Core, then restore the matching bridge and console. Older peers retain the original restriction.

### Paired room programs

A paired, area-aware, native Assist speaker with playback enabled can negotiate
`room_program_version` 1. Use matching bridge and adapter files. Set
`"room_programs": true` in the private bridge configuration to opt in. The
existing room, identity and approval checks still apply. No new HA permission
or service is required. Older peers keep the previous behavior.

* “If the TV is playing, turn on the lights” uses fresh local playback state.
  “If the lights are off, pause the TV” checks all lights in the speaking room.
* “Turn on the lights and turn off the movie” checks the commissioned room
  controller and the active source, confirms the lights, then ends Apple TV
  viewing. A game on a different input blocks the plan. A viewing change
  requires explicit current speech, must come last, and cannot be conditional.
* “Start stopwatches called tea and rice.” “Lap the tea stopwatch.” “What’s running?”
  [Room clocks](#room-clocks) keep those elapsed times independent. “Which timers are
  active around the house?” checks visible countdowns separately.
* “Search for a TV app” with an app name checks the paired player's app list
  without launching anything. “Open the App Store” opens only a unique,
  advertised App Store. The person at the TV handles installs, PINs and payment.

With `room_media_version` 1 negotiated on both peers under that same opt-in,
the room program can open one exact installed app or change Apple TV playback
and include one bounded receiver adjustment. A source startup or shutdown
must remain the only AV operation, last and unconditional. Never use an app
search as permission to launch, install or buy something.

* “Pause the movie and turn the TV down two clicks” checks the local route,
  receiver input, current volume and ceiling first. If the source or level
  changes during the plan, stop and report what did happen.
* “Open Netflix and dim the lights to 20 percent” requires an exact installed
  app. An accepted launch without app feedback stops later steps. A player
  status response may include numeric time remaining when the app exposes
  a reliable playback timeline. It excludes the title.
* “Switch from Apple TV to Xbox” adds a private starting-source condition from
  the current utterance. Only a commissioned projection room may start or
  change a service. If the actual source differs or the room is off, stop.
* “Dim these lights a little” reduces lit local dimmers by five percentage
  points. “Lower the shades by ten percent” subtracts ten points from each
  measured position. Relative adjustments use `adjust` and signed whole points
  from 2 through 20 in magnitude. They may be paired with each other alone.
  Missing, changing, mixed fixed or out-of-range readings stop the operation.
  Off lamps stay dark. Moving shades, pool covers and projection equipment
  cannot be targeted as ordinary window shades.

The [household field guide](HOUSEHOLD_GOALS.md) renders examples with the
same schema, program compiler and initial-state interpreter. The offline CLI
and HTML have no device execution path.

The model emits a typed `room_program` or compatible ordinary tool proposals.
The bridge accepts one to six ordered steps for lights, shades, fans and at
most one TV operation plus compatible audio when supported, up to
24 targets. A simple independent lights or shades plus pause or resume pair
can still use the verified shortcut path above. A room program never evaluates
model code, accepts arbitrary service identifiers or schedules future work.
Web lookup, approval prompts and unrelated tools stay separate.

For independent requests, the bridge puts the one permitted viewing change
last before preparation and maps each result back to the original call. This
works in either proposal order. A spoken sequence or condition requires an
ordered program. Its steps are never sorted. An unsafe order stops the plan
before any device changes.

HA resolves all steps in `room_prepare`. The bridge interprets each guard
once against that snapshot. HA recomputes the selected indices and checks
the device identities, current state and area under reservation in `room_run`.
Preparation expires after four seconds and is single-use in the same paired
turn. Unknown conditions fail closed. A false condition skips that step.
A failed preflight issues no commands. During execution, later steps stop
on failure or uncertainty. Earlier successes remain in effect. Each receipt
distinguishes confirmed, requested, skipped and unexecuted work. Never replay
an uncertain write. Controller feedback cannot prove physical travel.

Run `python -m unittest test_household_goals test_room_program test_combined test_paired_tools test_television test_tv_audio test_viewing`
with fixtures before enabling. To disable the feature, remove the bridge opt-in
and restart the bridge while idle. Restore the matching adapter tree and
restart Core for a full rollback. Keep the existing private profiles intact.

### Zone comfort

“Warm this room by two degrees” increases the current setpoint by two Fahrenheit degrees. “Lower the office thermostat one degree” decreases that zone's setpoint. Specify a change of one to five whole degrees. For changes larger than three the existing administrator check still applies. An absent, ambiguous or disconnected thermostat, auto mode, a changed target or an out-of-range result blocks the change.

The speaker's current request must match the room, direction and amount. A request for a temporary hold, named schedule, or all zones cannot fall back to an ordinary setpoint change. The approved controller checks the baseline again before writing. No new mode, program, automatic expiration or remote verb is introduced. Raising a cooling target reduces cooling. It does not start the heater. Report the new target only on confirmation.

“Why is it cold in here?” checks measured temperature, mode and target. The reading can explain a disconnected zone, a cooling setting or a target already reached. A temperature below target cannot establish whether the equipment has turned on or whether it has a fault. If there is no controller telemetry about output, say what is missing.

### Room clocks

Use a stopwatch to count up without sounding an alarm. “Start a stopwatch” still works. “Start two stopwatches called pasta and sauce” uses one start instant. If you ask for two without naming them, give both names when asked, within 45 seconds in that room. You can always repeat the full request with both names.

* “Pause the pasta stopwatch” leaves sauce running. “Resume the pasta stopwatch” continues from that elapsed time. A lap records a split and keeps counting.
* “List my stopwatches” includes stopped results. “Reset the sauce stopwatch” clears just that one. If multiple exist, use the name, or “unnamed” for the original one. A conflicting pair, duplicate name or full room starts neither new clock.
* There are up to eight independent clocks per speaking area. Elapsed time uses a monotonic clock. A bridge restart clears the watches and any pending request for names.

Countdown timers belong to Home Assistant. “Which timers are running in every room?” reads the timer status available to the speaking satellite. The summary is spoken. Where HA supplies a device with a clear area, give that area alongside the remaining time. Otherwise report an unknown room. Include totals, paused state when requested and any omissions past the first twelve. Running timers come first. No remote controls or delayed household commands are added.

### Bathroom path

This is optional and local to a paired projection room. An untaught path cannot trigger a shutdown. To teach one, turn on only the eligible lights you want on the way to the bathroom, at the brightness you prefer. Lamps in a different HA area cannot be part of this path.

1. Say “Teach my bathroom path.” Check the count and levels. This preview changes nothing.
2. Say “Save my bathroom path” within two minutes. An intervening lighting change, a different pairing or a controller change requires a fresh preview. Saving replaces the previous path for this pair.
3. “Show me my bathroom path” checks the saved set. “Light my path to the bathroom” raises those lights and leaves brighter or unrelated lamps untouched. “Forget my bathroom path” deletes the saved set.
4. “Good night, leave a path to the bathroom and put away the projector” checks the current room service and lamps, verifies the lighting, then asks the controller once to end that service. Active player content gets the normal pause attempt. The controller owns all motor movements. A changed source, busy room or failed readback can leave lights on without a shutdown. Check status before trying again.

A slow controller check can use the time available for lighting. In that case the operation stops before a lamp changes. A missed lighting deadline can leave the lamps changed but prevents a shutdown. No movement is retried.

Good night alone has no effect. This tool neither senses where someone is walking nor certifies a safe route. The private atomic HA store keeps hashed lamp associations and levels, never a scene or a stored power command. Preserve the store through rollback. An earlier release ignores it.

For ordinary shade controls, require consistent direction and position before claiming full opening or closure. An opening, closing, partial or conflicting report is inconclusive. Leave a moving motor alone.

### Movie volume by app

Use the paired movie room with a commissioned receiver and the movie
volume feature advertised by both peers. The numbers use the controller
slider. Only integer levels from one through the configured maximum
(up to 65) can be set.

* “Remember 56 as my Netflix movie volume.” This saves a preference
  without touching equipment. Name one installed app and one level.
  Giving a new value replaces just that app's preference.
* “What’s my default volume for Netflix?” “List my app volume defaults.”
  The list only names uniquely identified installed apps with saved
  values. A missing catalog requires checking again when available.
* “Start movie night with Netflix.” A saved value takes precedence over
  the commissioned default only for a movie session naming the app.
  An ordinary app launch leaves sound alone.
* “Start movie night with Netflix at volume 49.” A one-time value wins.
  It never replaces the saved level. A repeated setup call cannot change
  the volume on an existing session. Use a normal receiver adjustment.
* “Forget my Netflix movie volume.” A future setup uses the commissioned
  level. This leaves any ongoing session and current receiver alone.

Stored values are indexed by hashes of the speaker, area, route and app
label in a private HA file, `.storage/jarvis_input.movie_levels.<entry id>`.
App names must resolve uniquely at use time. Mute, source checks, verified
readback and manual adjustments take precedence. A changed receiver or
room does not inherit these preferences. To roll back, restore both peers
and remove the new module from the old adapter. Retain the private store.

### Fading lights and preserving rooms

A paired adapter advertising `scoped_lights_version` 1 accepts these additional `room_lighting` requests. The bridge binds the duration and all room names to the complete current utterance. The model supplies only an action. A partial or ambiguous request cannot authorize an instant off or whole-house fallback.

- “Fade the room to dark over ten minutes.” The adapter asks lit Lutron dimmers in this room for one native transition lasting 1–600 seconds. It checks for a stable roster of up to 24 lights. An unavailable lamp or missing transition capability on an active dimmer stops the plan. Off lamps and fixed switches stay alone. A receipt confirms dispatch only. To override the transition, request a specific new brightness or use the physical dimmer. There is no later job to cancel.
- “Preview turning off all lights except the nursery.” Reports a target count and exact protected areas. It creates no approval.
- “Turn off every light except the nursery and study.” Requires house scope and one to four distinct, named areas with registered Lutron lights. A configured room alias may identify an area. Unknown or ambiguous areas, groups, missing assignments or duplicate identities stop the request. The separate Home Assistant administrator must review the named exceptions and other light targets within two minutes. Approval rechecks the roster, permissions, identities, current targets and configuration, then submits one pinned light command. Separate switches, keypads, scenes and other domains are excluded.

### Lighting memory

The `room_lighting` tool needs paired version 1 for lighting, a verified
speaking area, native assist, existing light permission and room programs.
Use these operations by themselves. A look contains percentages and on or
off state for the room's eligible lamps only. It contains no commands,
user data about who spoke, scene invocation, playback or temperature.

* “Save these lights as Reading.” Choose a short spoken name. To change
  a saved look, say “Replace my Reading lights.” Save up to 16 named
  looks per paired origin. “Capture this room just as it is so I can get
  it back later” replaces the single unnamed lighting snapshot.
* “List my lighting presets.” “Preview my Reading lights.” “Restore my
  Reading lights.” “Bring back my saved lights.” “Forget my Reading lights.”
  The Evening look must be saved before a guest request can use it.
* “Set the cinema lights without starting a movie.” Only lower lit dimmers
  above 15 percent. This portable rule can target one explicitly named room.
  A saved look always stays with its original speaker and room.
* “Remember these lights for movie night.” Store the current lit dimmer
  levels as ceilings for a future movie setup. Previously dark dimmers
  keep the usual 15 percent ceiling if lit later. Always leave dark lamps
  off. An explicit level takes priority. “Forget my movie night lighting”
  removes this preference. A changed fixture requires a new preference.
* “Undo that.” Within two minutes, undo just one verified local lights
  change when every affected lamp still matches, including its update
  timestamp. Intervening actions invalidate the receipt. A missing or
  changed receipt, mixed command or restart disables this shortcut.

A privileged scene, stale fixture, changed registry binding, unavailable
target or group exceeding 24 lamps cannot be replayed through this tool.
A failed write can be partial. Do not retry it automatically. Saving an
existing look requires an explicit replace. Re-read the roster on every
apply. There is no background listener, scheduled event or hidden trigger.

Home Assistant keeps named levels, the unnamed snapshot and optional
movie preference in its private, atomically written
`.storage/jarvis_input.lights.<entry id>` file. Names are local text.
The private origin and registry mappings are stored as hashes. Only
explicit list requests return saved names. Undo receipts are volatile.
Use `test_lighting_memory` and `test_paired_tools` offline. Run
`check_assist_core.py` in an isolated Core environment to exercise the
private store. To roll back, restore the matching bridge and component,
including removing the new module from the old tree, and restart Core.
Preserve the private store for re-enabling. No existing policy changes.

### Room names and learning

For an assigned suite microphone, a short list of related registry area names accompanies the request. No light or device state is sent in this hint. A shared prefix never makes two rooms interchangeable. For other names the bridge can ask for rooms on demand. A [shortcut](ROOM_SKILLS.md) can reuse a complete verified plan. The normal target, permission, approval and readback checks still run on each request.

### Optional public search

Enable \`public_web\` as a boolean on the bridge only, with the existing
\`catalog_model\`. Leave it absent to keep the earlier catalog-only behavior.
Add private names and distinctive local terms to \`web_private_terms\` in the
protected configuration. Keep those terms out of Git. Only a paired, assigned
speaker with the native tool set receives the search tool.

Use \`web_lookup\` for public questions and film identification from clues.
A short keyword query is sent to the Responses web search tool. Local checks
reject common private patterns and configured terms but cannot identify every
personal reference. Never attach raw voice, transcripts, account details or
home data to a search. Verify the completed search and citations. The console
renders clickable sources while the diagnostic trace is retained. No page is
opened by the bridge. The voice model receives the short answer and host names.

A web lookup occupies a standalone turn. Mixed calls are refused and the
provider connection is released from service after the answer. A separate
request can use the spoken title with the existing catalog controls. A listing
does not establish playback. Test with \`python -m unittest test_public_lookup
test_paired_tools\`. Run the local console browser suite before releasing.
Remove the opt-in and reload the bridge to disable. No HA enrollment changes.

### Optional TV receiver volume

Commission only after checking the local Apple TV device and the receiver input and calibrating a controller reading. This adapter supports a CINEMA 40 with variable main-zone output and a Blu-ray input renamed Apple TV. Put a private `tv_audio.json` next to the pairing policy, mode 0600, outside source control. An illustrative profile follows.

```json
{"room":"Study","host":"10.0.0.5","mac":"020000000005","device":"paired-tv-device-id","movie":62,"ceiling":65}
```

The device must equal the paired Apple TV in that area. Only the room's verified voice origin gets the volume tool. The original Apple TV path rechecks the player, remote, receiver identity and selected input. It reads and changes the receiver directly on the trusted LAN. The 0–100 slider maps to 0–98 in half steps. The movie setting requires an explicit request. Ordinary playback never changes volume. Increases above the configured ceiling are blocked. A direction conflict, changed source, changed level or muted receiver prevents a write. Audio uses one write with checked readback. This base profile has no unmute, power, input switching or other-zone action. The receiver addresses, pairing secrets and device identifiers never enter the tool schema. Remove the private profile and reload the adapter to disable it.

Simulate the path with `test_tv_audio.py`. Live commissioning can use the receiver identity and status endpoints with all write URLs disabled. Keep a physical volume test separate.

### Sound for a movie or console

A paired local projection profile with startup enabled and a calibrated
receiver can negotiate `receiver_version` 1. This extends `tv_volume` without
accepting device addresses or input strings. It is absent on a fixed TV,
earlier peers and speakers without a matching origin.

* “Turn down game audio by two clicks.” Check the selected controller
  service and the exact receiver input and label. A console route works
  with the separate TV player asleep. Naming Xbox or PlayStation narrows
  the request to that input. “Set the game volume to 42” still obeys the
  speaker's installed limit and controller scale.
* “Mute the receiver while keeping playback running.” Set the discrete
  mute state and verify the unchanged level. “Unmute the movie” requires
  the player route and a safe level. A request above the configured
  ceiling stays muted. An override, unknown state, inactive service or
  switched input cancels the operation or yields an uncertain result.
* Use these extensions alone. Require an exact request and one live
  source. Keep playback, power, input selection, music speakers and
  sound-processing modes unchanged. Never retry a missing receipt.

Run `python -m unittest test_receiver test_tv_audio test_paired_tools`.
Restore the previous bridge and component together to withdraw the
extension. The existing private policies and source map remain intact.

## Authority and independent approval

A paired microphone identifies a device. It cannot authenticate a person. An ordinary room command can directly change lights, fans, window shades, permitted audio controls and small supported comfort settings. Station and catalog playback retain the [paired player rules](PAIRED_TOOLS.md). Only configured standalone speakers accept transport commands. A pending review cannot authorize any other request.

Whole-house plans, groups over 24 targets, scenes, named equipment switches, supported pool controls, speaker regrouping, Sonos volume above 50 percent, high-volume unmute and major climate changes require review. For mixed plans the entire request waits. An HA administrator opens **Settings → Devices & services → Jarvis Paired Input → Configure**, checks the proposed targets and values, then checks the box and submits once. Submitting unchecked declines. There is a single two-minute pending request held in memory. A different account, expired request, changed target, consumed form or integration reload cannot approve it. Physical safety interlocks remain essential. Pool covers and identified waste disposals require local control. No security disarming, access grants, administrative changes, purchases, raw camera streams or external messaging are implemented.

## Enable on a compatible installation

Start with the verified [paired setup](PAIRED.md) and [mutual TLS](PAIRED_TOOLS.md). Keep private files out of both the repository and prompts. Back up the two current versions, policy, assistant selection and settings fingerprints.

- Install the complete `home_assistant/custom_components/jarvis_input` directory, including translations. Check configuration before a planned Core restart. This experiment uses version-dependent Python interfaces. Recheck the pairing gate, available intents, Lutron room metadata and recorder after Core updates.
- Set `"native_assist": true` in both the external bridge configuration and the HA adapter policy. The two flags negotiate the model's tool menu. The adapter policy is the local authorization boundary. Remove its flag and reload to revoke house tools. Keep `lights`, `playback`, `players` and `followups` explicitly scoped as in paired tools.
- By default supported HA entities must be exposed to the conversation assistant. With explicit owner approval, `"house_scope": true` in the adapter's private policy additionally includes supported enabled entities outside the default exposure list. This does not edit HA exposure settings or user roles. It can include future supported devices. Lists still require a unique exposed shopping list. Leaving this flag off limits discovery. The legacy lights and playback policies remain independent.
- Optional adapter settings include `"room_aliases": {"Study annex": "Studio"}` and `"readiness": true`. Aliases should map each actual room to one canonical room. Avoid merging distinct spaces. Readiness writes local counts, capability names, timing, match routes and smoke-test status to `.jarvis_paired/readiness.json` at startup. It issues no commands and sends nothing to the model. Remove this flag after commissioning if unwanted.
- Use matching versions of the bridge runtime modules listed in [paired streaming](PAIRED.md), including `home_tools.py`. No long-lived HA credential is needed on the bridge. Verify startup, device selection, local wake and the original fallback. The public code supplies no site settings or credentials.

### Music with an initial level or local lights

Use one paired music play operation. A catalog selection or a usable queue or station is resolved before changing volume. With a known album, try “Play Kind of Blue in the kitchen at volume eighteen.” Use “Play music only if it won’t interrupt anyone else” to protect other playback. A named, approved, standalone Sonos must be unmuted with a safe starting level. Explicit levels from 1 to 50 are verified on the speaker before starting. The ordinary protected receiver rule still applies. An occupied or paused target cannot satisfy the idle condition. A registered viewing room needs a local verified off observation. Grouping and occupancy are different questions.

“Dim the lights and start my music” preflights both sides. It lowers lit dimmers in the speaking room by five percentage points only after observing playback. It leaves off lights, on/off switches, scenes and the prior AV source alone. Manual changes or a lost receipt stop unfinished steps. A confirmed speaker level can remain if playback fails. Report that partial result and never repeat the command. Player state alone cannot prove audible output or the identity of the recording. Ordinary standalone playback keeps its existing queue, limits and station fallback.

Run the synthetic music plan and paired instruction tests, then the empty Core test with its fake player. Restore the previous bridge and matching adapter together to roll back. No music account scope, profile change, new job or storage is required.

## Acceptance and rollback

For Core compatibility, copy this directory's `check_assist_core.py` and the adjacent `home_assistant/custom_components/jarvis_input` tree into a fresh directory in a Python environment with the target Core and Wyoming libraries. Run the following from that directory as a separate process. It creates an empty temporary home with synthetic entities. Never import the checker into the running server.

```sh
python3 -I -B check_assist_core.py
```

The check exercises installed intent matching, service arguments, percentage conversion, isolation of the pool cover, a timer lifecycle, list output filtering, the administrator form, readback and replay rejection. Actual services are mocked. It cannot establish device connectivity or validate the microphone. Treat failure as a compatibility issue before a rollout.

From the repository root run `make setup`, `make test`, `make demo-voice` and `make replay-voice`. Tests exercise simulated targets, a real loopback TLS exchange, missing scope, ambiguity, inactivity gaps, stale approvals, duplicate effects and false success reports. Live checks require explicit authorization and isolated doubles first. Check real readbacks against HA, then supervise one reversible fixture change, restore it and verify. Measure time to first useful sound at the satellite separately from bridge time. Keep normal logs free of audio, transcripts, names and service data.

For rollback select the verified local assistant on this satellite first. Stop the correct idle bridge, restore its previous launcher and runtime, restore the previous component and policy as a matched pair, check Core configuration and restart. Preserve original certificates and other settings. Verify the local assistant, affected assistant and protected configuration independently. Revoking an in-memory request does not undo an action already sent.

## Paired Apple TV

With native Assist and playback enabled, configure the optional private policy
field `apple_tvs` as a map of room names to paired Home Assistant device IDs.
Keep the IDs out of source control. The Apple TV remote and player must be
enabled on the same integration entry and assigned to the named room.

Ask “Is the Den Apple TV playing?”, “Pause the Den TV”, “Resume the Den TV”,
“Skip forward on the Den Apple TV” or “Open Stream Plus on the Den Apple TV”.
Skip moves one step forward or backward. App launch uses one matching installed
source, ignoring punctuation and treating + as plus. A dispatch receipt alone
can establish only that the command was sent. It gives no evidence of progress,
completion or what appears on screen. The model gets that evidence limit when
the result arrives and can phrase its reply naturally in the user's language.
This basic mode excludes title links, power, raw remote keys and purchases.
Test with synthetic services via `python -m unittest test_television`.

### App inventory and title offers

An installation question uses the paired inventory. Never launch a candidate, type into a field or browse a film catalog to check if an app exists. Require an explicit request to open the App Store. Installation and any account interaction stay with the viewer.

The optional bridge setting `"semantic_review_model": "gpt-6.2-sol"` requires a private journal, native paired TLS, area routing and room programs. On an eligible media adapter the voice model proposes a tool call. A separate text-only check compares the entire proposed batch with the final current utterance before a TV change, player position change, title launch, on-screen search, movie session change other than a clear local setup cancellation, countdown or shopping-list change, music playback, receiver changes, home controls, local lighting or movie preferences, exit path changes, explicit review markers, ordered programs and supported parallel actions. It receives only the utterance, originating room label and proposed public arguments. It sees no previous dialogue, credentials, recorder data or tool results, has no tools and requests no provider storage. It can emit only one decision label. Its result is never an authorization credential. Existing device restrictions and confirmation rules remain authoritative.

Agreement binds the complete ordered proposal, final transcript, originating room and active paired turn. It lasts only for that dispatch. On the configured path, the bridge validates the agreed fields and limits directly. It cannot upgrade a title request into a theater setup, change the order, ignore a condition or infer additional parameters from English wording. Home Assistant resolves the destinations, confirms authority, checks initial facts and verifies results. Direct local viewing changes require an explicit typed source. An explicitly named origin becomes a checked source precondition on the authenticated link. A local player wake cannot be silently upgraded to display deployment. The paired controller retains the existing source, identity, activity, power and movement checks. The legacy parser remains for deployments without the meaning check. Neither a timeout nor disagreement falls back to it.

### Parameters and authority

On the reviewed path, the model supplies a duration in seconds for a lighting fade, an explicit list of exempt rooms for a broad lighting change, and a source constraint for a named console. Only a commissioned adapter can offer those fields. Missing or out-of-range fields cannot trigger a broader substitute. Room-wide exceptions still require Home Assistant admin approval before a write. A receiver operation is bounded by the active input and controller limits. A saved movie level is separate from an immediate change.

Keep the first model responsible for interpretation. The independent check can decline the complete proposal but cannot fill in any argument. Code owns availability, authorization, unit and type checks, preconditions and measured outcomes. A private feedback marker must explicitly request review or learning. Corrections alone do not request manual review and the normal automated review process does not require a marker.

This path does not add a model round to ordinary read-only queries. The optional second pass on a mistaken write can only ask a matching read. A timer cannot replace a reminder or a scheduled device action. An order cannot turn into a shopping-list entry. The paired checker compares the proposed name, duration or item with the request. Stopwatch handling and unconfigured deployments retain their prior behavior.

The paired planner gets cross-tool rules and descriptions of its commissioned operations. The checker gets the contracts for the proposed effects. After an information-only decision the voice model can check movie setup, viewing status or playback status in the matching domain. It cannot repeat the proposed change.

### Reusing verified requests

The independent check can distinguish a self-contained local instruction from a request that depends on conversation. An exact repeat after another wake can take the short path only when a matching Home Assistant receipt proves the original operation, room, devices and target count. Current capabilities, owner enablement and target binding are checked again. A speculative voice reply may already have started, but it cannot invoke a tool if the local path wins. The bridge plays a confirmation tone only after new evidence confirms the result.

Eligible requests include local lights, shades, fans, supported app launches, player pause and resume, and independent light or shade changes paired with TV transport. Explicitly ordered, unconditional local programs may also qualify under the [ordered program checks](ROOM_SKILLS.md#ordered-programs). Conditions, viewing power, movie setup, title selection and other effects still go to the agent. This feature adds no broad aliases. Differences in case, whitespace and apostrophe style normalize as in the existing caption path. A change in the other words or punctuation requires a new interpretation.

At most 256 wording fingerprints live in bridge memory. A restart clears them. The private skill book persists typed operations and evidence under the existing retention policy, without saving additional speech in that database. A paused or quarantined skill is ineligible. Conflicting interpretations suppress fast reuse. A missing model, ambiguous outcome, interrupted response, unconfirmed delivery or changed target never grants a shortcut.

A disagreement or missing evidence stops the entire batch. For a question, the voice model can recover once with a constrained read. Sources include app inventory or title search for video, receiver status for sound, and the corresponding catalog, preview or status for other supported tools. No other action can follow. A timeout, incomplete transcript, changed origin or invalid output cannot cause a retry. The private trace records the decision, model and duration. Status questions and catalog reads have no second model round. This is a distinct model call with its own latency and cost. Run `test_effect_review` offline and compare model accuracy separately with invented requests and disconnected players. The catalog checks below still apply if an operator leaves the semantic check off.

For a film, the catalog must supply a matching release, a cited provider title URL and a current streaming option. A public listing cannot establish entitlements. If an unnamed preferred service lists only rental or purchase options, resolve another configured, installed service before any launch. A named service never changes automatically. Ask about conflicting IDs or remake years. When no streaming option can be verified, leave the player, lighting and room controller alone. Do not retry a details page or send Select.

Run `test_video`, `test_film_start`, `test_voice_area`, `test_television` and `test_room_program` with simulated players. Keep speaker and screen validation separate.

### Start or switch a viewing session

A projection profile with `"startup": true` advertises version 3. Enable this
only after commissioning each source, the native power-on sequence, input
feedback and movement interlocks. Leave the flag absent for end-only sites.
The verified speaker can request “turn on Apple TV”, “switch to PlayStation”
or “turn the Xbox on”. Require a standalone model call and affirmative final
speech naming the same local source. Never learn or replay a service write.

Check the controller, receiver identity, input labels and current route.
For standby, require idle services and stowed feedback. For an active room,
require one matching source. If already selected, do nothing unless the
Apple TV reports off and its own remote can send a discrete wake.
Otherwise the restricted controller accepts only `view-start TARGET PREVIOUS`
with a commissioned target and a measured prior source or `off`. It must
repeat the state check under the same lock used for shutdown, reserve the
transition durably and select the target once. Never cycle power to switch
inputs. Stop on disagreement, a moving system or a recent reservation.

A sent request is pending. Claim selection only after a matching controller
and receiver report. Physical travel, console power and a picture need
independent observation. Simulate first. Leave first physical use to the
operator. To disable, remove the flag, reload and restore the matched
end-only controller and bridge. Do not clear an in-progress reservation.

### Movie night

A commissioned projection room can offer `movie_night` when both peers support
media programs, local light control and receiver volume. This requires the
version 3 viewing profile and `movie_night_version` 1 on the authenticated
turn. The fixed display and earlier peers retain their existing capabilities.

* “Get everything ready for a movie.” Start Apple TV through the room service,
  or reuse a route that is already active. Use the calibrated movie level.
  Lower lit dimmers in this room to at most 15%. Leave darker lamps, fixed
  switches, shades, other rooms and music groups alone.
* “Let's watch Netflix. Set everything up for a movie.” Also open the exact
  installed app. “Set up Apple TV, open Netflix, dim to 20 and use movie
  volume” supplies a different ceiling for this session. Reject a conflicting
  app or level, a different room, another playing app or an active game.
  An app opening proves neither a title selection nor playback.
* “Is movie night ready?” Read the current operation. “Cancel movie night
  setup” withdraws pending steps. A clear standalone request with a complete
  primary caption skips the second model check. The original speaker, room,
  resources and active starting phase must still match. Other phrasings can
  require the meaning check. Cancellation cannot reverse a command already
  sent or act as a physical emergency stop.
* “Take a movie break.” Pause an identifiable item and restore the dimmers
  changed by the session. “Resume movie night” requires the same paused
  item and app. “Restore pre-movie lighting” touches only the saved dimmers,
  even if the theater is already off. Skip manual changes. The record belongs
  to this speaker, room and equipment for up to six hours in memory. Reloading
  clears it. Use a separate explicit room shutdown to put the theater away.

A start receipt means work has begun. Keep the exact route, receiver, player
and lamps reserved during one bounded warm-up. Never retry controller motion.
The controller may supply `observed_source` on a read-only busy result only
when the complete live service and signal checks pass during a movement lock.
The lock remains in force for all further starts and stops. Require separate
receiver identity, input and volume checks. Stop on drift, uncertainty, loss
of the original authority or the 82-second deadline. The service may wake a
sleeping player once after both route checks. Re-read app and audio before
lighting. No saved command queue or delayed action survives a restart.

Test with `python -m unittest test_movie_night test_paired_tools`. For attended
commissioning, observe a cold start and each physical travel limit separately.
Check the app, measured sound and lamp levels, move one lamp by hand, then
verify break, resume and restore. Check the existing room shutdown separately.
Keep configuration and field observations in the private runbook.

### Transfer the current movie

“Move this movie to the other TV and keep my place.” A named destination
such as “the Den TV” must resolve to that same unique display. The paired
origin is the source. The `move_movie` option on `tv_position` requires
`movie_move_version` 1 and catalog playback on both peers. Commission
exactly two Apple TV players with distinct rooms, paired speakers and the
existing fixed and projection profiles. Both room services must already
be on Apple TV. This capability cannot turn on a screen, select an input,
set a volume, change lighting, change profiles or shut down a room.

Require a fresh timeline, the same app, content ID, title, duration and
reported release year, and a seek-capable destination. An unrelated film,
an active viewer or a missing identifier blocks the move. A paused match
can be aligned directly. An idle destination also needs the exact typed
catalog link verified when the current item began. That receipt stays in
Home Assistant memory for use within six hours of playback, expires on
reload and is never constructed from Now Playing text or a content ID.

Reserve both displays and the receiver. Recheck the origin, services,
media and equipment through the operation. Verify the other player is
playing within three seconds of the source before pausing the original.
Both can be audible briefly during the change. A slow or missing receipt
can leave a partial outcome. Report the confirmed steps and the original
time when available, without a second command. The operator can cue the
same film on the other player, pause it and ask again.

Run `python -m unittest test_movie_handoff test_film_start test_playback_position`
with synthetic speakers. For rollback restore the matching previous
adapter and bridge together while idle and remove the added
`movie_handoff.py` module from the new adapter only.

### Playback position

With a commissioned local viewing profile and paired media programs, the
adapter offers `tv_position_version` 1. The bridge requires both peers to
participate. Earlier peers keep the ordinary playback keys. Use the active
player in the speaking area only. Examples include “Go back exactly 45
seconds”, “Jump to one hour and twelve minutes”, “Restart this movie from
the beginning” and “Play the next episode”.

* Home Assistant checks the bound player, remote, selected input and player
  capability before issuing a single seek or next-track command. This cannot
  wake equipment, start a source, press an arbitrary key or change rooms.
* Require a recent timestamp and stable program identity. Seek within a
  finite duration. Account for elapsed play time and preserve play or pause.
  Confirm with a newer position observation. A missing update is uncertain.
* Next episode requires a numbered series. Confirm a new item one episode
  ahead within the same series, season and app. The app can ignore the
  command or change to a different item. Never retry or claim that an
  uncertain operation succeeded. Keep program IDs and titles inside HA.
* Ask for units for two-part times. A standard skip cannot stand in for
  seconds, chapters, ads, language tracks or credits.

Run `python -m unittest test_playback_position test_paired_tools` in the
voice app with the development environment. To withdraw the capability,
restore the previous bridge and component together and restart Core. No
profile or permission change is needed.

### End a viewing session

“Turn off the Apple TV” and “I'm done playing” can end an active projection
session in the speaking room. A pause keeps the picture up. A bare “stop”,
a missing transcript or an ambiguous source needs clarification. A verified
current-turn transcript and a standalone request are required. No shortcut
may replay this action.

Enable this only after independently verifying the installed controller's
service-off command, projection shutdown and native lift and screen interlocks.
The existing restricted controller connection must support `view-status`
and `view-end` for explicitly commissioned sources. It must verify the
local project and live route, reject repeated commands and own all motion.
Keep the local profile and all controller details outside version control.

Place `viewing.json` (0600) beside the private receiver profile. Set `room`,
`speaker` (voice device ID), `satellite` (satellite entity ID), `device`
(paired Apple TV ID) and `receiver` (receiver identity). Map each approved
source in `inputs` to a three-string array of input code, physical input
name and displayed name. Validate only the connected sources. Remove this
profile and reload the adapter to disable the capability.

Start with `python -m unittest test_viewing` and a read-only status check
on the assigned satellite. The adapter cross-checks the receiver, attempts
a discrete pause for active Apple TV playback, then rechecks before ending
the service. Games skip the pause. A sent request, a paused player and
confirmed power feedback are separate results. Controller signals cannot
prove physical travel or console sleep. Have the owner observe the first
shutdown with a clear path and allow for projector cooling. On uncertainty
check status and the original controller before trying again.

### Fixed TV and short replies

A separate fixed TV can use the same phrase as the projection room. Place
`panel.json` (0600) beside the private pairing policy, with the following
fields. Example values are fictional.

```json
{"room":"Study","speaker":"desk-unit","satellite":"assist_satellite.desk","device":"paired-tv"}
```

The speaker, satellite, player and area must each be distinct from the projection
profile. The area and player must match the configured Apple TV. Advertise
`viewing_version` 1 for end-only projection, 2 for the fixed TV or 3 for projection with startup. An older bridge
ignores the new version. No remote target or controller name is model-selectable.

Commission a separate restricted controller operation for `panel-status` and
`panel-end` with exactly one source, `apple_tv` or `switch`. Verify the active
service, display and audio route, decline competing sources and guard against
repeats inside the controller. Require its area to match locally. Use the
controller's service, TV and receiver power feedback. There is no lift or
screen operation on this route. A game request ends the TV session without
a game power command. Use “I'm done playing” or explicitly name Nintendo
Switch. A bare reference to a switch could mean a light.

For a single verified end request the next voice response receives only a
short, fixed acknowledgment instruction. The normal answers are “Done”,
“Already off” or “Switching off” while feedback is pending. Keep a failed
pause, refusal or uncertain write visible to the model for a brief explanation.
Status queries keep normal answers. The acknowledgment is scoped to one
response even on a reused connection. Check actual speech separately.

Run the viewing and paired tests and a read-only status check before a user
tries the first shutdown. Remove the fixed TV profile and reload the adapter
to disable it independently. Preserve the separate projection profile.

### Local watch requests

On a paired projection speaker with semantic checking, video and movie
setup enabled, “Let's watch The Snow Clock” requests the named work here.
The bridge checks supported installed apps, searches their US catalogs,
prefers a direct streaming link over an aggregate listing and preserves
a named provider. It can expand a familiar title abbreviation. A provider
answer can complete the immediately preceding question on this speaker
for 90 seconds if the earlier turn requested that title and took no action.
No stored shortcut, previous assistant suggestion or bare assent can
supply a missing request to watch.

The adapter starts the configured Apple TV activity from off, watches the
route through warmup and attempts one validated title link. Ordinary
watch requests leave volume and lighting alone. Ask for movie night to
include those presets. Use movie night status or cancel during startup.
The accepted goal lives in the room session in memory and expires on
restart. Status distinguishes startup from confirmed playback. An app
may still present a profile chooser, sign-in or episode list. Never infer
entitlement, episode progress or actual mechanical travel from the link.

### Named movie starts

“Set up movie night and play The Snow Clock on Netflix” is one request. With
the projection profile, movie sessions and catalog playback enabled on both
peers, the speaker can specify a title in `movie_night`. A standalone “play”
uses the usual title tool and cannot commission a room or move a lift.
An app-only setup still opens the app without choosing a film.

* Verify the words, room, requested service, optional release year and any
  one-time settings together. Consult the paired player's installed list
  and the existing public video catalog. A sleeping player may have no
  cached list. Absent, ambiguous and uncited matches leave the room alone.
  Public text or a provider URL is never a household instruction.
* On an exact match validate the provider identifier again at the paired
  controller. Check current playback, the room and the receiver before the
  one link. A muted, conflicting, unexpected or too-loud route can stop
  progress. A start receipt only means setup is underway. Check progress
  with “Is movie night ready?” Never infer physical travel from software.
* Observe the foreground and Now Playing data for up to 62 samples at
  100 ms intervals. An already playing matching title needs no link.
  Resume only a newly observed matching paused item, at most once.
  No remote Select, purchase, account or install action is available.
  On a details page or unconfirmed playback, the room may already be on.
  Leave the light levels and volume untouched. A viewer may need to press
  Play. The player can omit the release year, so report it only when seen.
  Never infer availability under a subscription from an installed app.
* Only confirmed playback can advance the named start to the volume and
  dimmer steps. Recheck the title before pausing and resuming. A later
  status report reflects the current title and any changed controls.

Use isolated fake devices for testing. Upgrade both peers together and
keep the prior pair for rollback. An older adapter rejects the new field.
Restore the matching prior pair while idle and validate both profiles.
Do not send a real link or move equipment as part of the release checks.

### Video search and title playback

Use matching versions of the bridge, including `video_catalog.py`, and the entire
paired component, including `video.py`. Keep both sides disabled until ready
to commission. Preserve the rest of each private configuration. For the bridge,
merge these fields into the existing paired profile.

```json
{
  "video_enabled": true,
  "catalog_model": "gpt-5.4-mini",
  "video_services": ["Apple TV", "Netflix"],
  "video_seen_titles": []
}
```

In the private adapter policy set `video_enabled` to true alongside existing
`native_assist`, `playback` and `apple_tvs`. Either endpoint can withhold video.
Roll back by disabling the bridge flag and reloading it, then restoring the
matched versions and policy as above. Preserve the previous catalog model if
one is already configured for music.

* “Find a winter comedy we haven't seen.” Discovery makes no player calls.
  It can skip locally configured titles and the last 64 confirmed starts in
  this bridge process. That is partial household history. It cannot identify
  viewers or read individual streaming profiles.
* “Search Netflix for detective shows.” Jarvis reads out catalog matches.
  “Show search results for Snow Clock on the Den TV” instead requires the
  installed Search app, initial keyboard focus off, then Search foreground
  and new focus on the paired device. Other apps never receive typed text.
* “Play Snow Clock on the Den TV.” The bridge narrows the US search to supported
  installed apps and ranks Apple TV ahead of Netflix by default. Naming an app
  restricts the lookup to that service. Public listings do not establish rights
  on the viewer's account. Remakes can require a year. A single lookup can use
  up to two web searches with the configured provider key. The provider sees
  public search terms, year and catalog names. Keep personal details out of
  queries. The bridge caches up to 48 successful lookups for reuse within ten
  minutes. Usual private turn diagnostics apply.
* The model cannot submit a URL. Only search-sourced paths can reach the
  adapter, which reconstructs a provider-specific title link and rechecks
  the target and installed app. It sends at most one launch. It may resume
  a newly observed paused session with matching app and title. It never
  presses Select, rents, buys, signs in or switches providers after a launch.
  Missing or mismatched player metadata leaves playback unconfirmed.
  Provider-specific routing and automatic start depend on the app.

Run `make test` from the repository root. The catalog and HA services are
doubles. The paired test uses a local TLS socket. Before physical acceptance,
check catalog-only results and provider latency separately. With an idle TV
and the viewer's permission, check each provider, a title page, playback
state, wrong-title rejection and Search focus separately. Leave uncertain
results unconfirmed. Verify that normal transport controls still work.
## Follow a Voice PE's area

After pairing, enable `follow_device_area` on both the bridge and the private
adapter policy to resolve local requests from the registered device area.
Keep the existing device and satellite IDs, TLS pairing and destination lists.
With this option on, an unnamed music request targets the room's configured
Sonos, a movie targets the paired Apple TV there, and “here” targets the
current area. A named room takes precedence. Only a fresh approved reading
with one matching label or alias can supply the local temperature.

To admit additional Voice PEs also enable `assigned_voice_pe` on both sides.
Commission the Nabu Casa Voice PE in ESPHome, give the device a single area
and explicitly select the same Jarvis assistant. That selection grants the
same voice tools, cloud processing and configured retention as the original PE.
Merely discovering a device or using the default assistant does not enroll it.
An intercom endpoint must still be configured separately. Keep destination
registrations current when moving a speaker, TV or sensor.

Each assigned device has its own conversation, provider connection, follow-up
window, tool channel and reply audio. Changing its area resets its context.
On each turn the adapter verifies the first audio frame against the device's
capture queue and consuming task, then checks subsequent frames and rechecks
the source before dispatch. Ambiguous streams are rejected. New private traces
include the room label.

The bridge keeps up to 16 device sessions including the original satellite,
evicting only inactive secondary sessions. All devices share the existing
30 requests per hour. Unrelated controls can run together. Competing writes
to the same targets return busy. Scenes require exclusive access and the
administrator approval queue remains shared. Two microphones hearing the
same wake can still start two turns. This does not select the closest speaker.
Changing the device's area in HA takes effect on the next request. A missing
or conflicting assignment never routes to the old room.

Verify with the synthetic area and paired channel tests in `make test`.
After rollout ask what room the device is in. To roll back to a single
pinned satellite, disable both flags on both ends and restore the static room
before reloading the adapter and bridge.
