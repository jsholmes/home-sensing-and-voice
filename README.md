# Home sensing and voice

## Engineering handoff for Codex and T3 Code

**Design and implementation plan · No live deployment assumed**

**Recommendation — one repository, two independently runnable applications.** Give voice and sensing equal priority, separate owners, tests, release schedules and kill switches. Share only a small set of versioned contracts and test cases. This keeps the initial voice trial independent of shipping dates and lets a new sleep model fail without taking down the lights.

| Application | First independent demo | Must keep working when… |
|---|---|---|
| Voice · Josh.ai alternative | In two neighboring rooms, say “dim the lights” once. Exactly one room responds and one simulated command is issued. | Cameras, radar, the context API or the internet are offline. Ask which room if uncertain. |
| Sensing · automatic diary | Reconstruct a contact nap, transfer and wake window without manual timestamps. Show the evidence and uncertainty. | Both Voice PEs are muted, offline or running stock firmware. |

**First joint demo.** Ask “How long has the infant been asleep?” after she moves from a caregiver's arms to the bassinet. Answer with an honest range. In quiet mode show it silently on a Vestaboard. If the display is unavailable, leave a dashboard message without waking anyone.

### Start two coding sessions

**Voice agent** — Own `apps/voice` and `firmware/voice-pe`. Build a text-driven simulator before pairing hardware. Inject two wake events from neighboring rooms, one transcript and a fake Home Assistant light. Assert one action and one response. Simulate unclear speech, an unavailable sensor service and two different people speaking at once. Add `make demo-voice`. Proceed to the [voice trial](#voice) using two reference units on stock firmware.

**Sensing agent** — Own `apps/sensing` and `firmware/csi`. Build the [synthetic nap](#sleep-diary) first. Serve the timeline and a read-only context endpoint. Add `make demo-sensing`. Proceed to live adapters independently of voice.

**Shared work** — Agree on `contracts/v1`, `fixtures` and `deploy/sites` before branching. Use separate worktrees. Assign one owner for schema changes. Each application ships a fake peer. A combined test starts both, kills each in turn and checks the surviving app. Keep a single repo unless future distribution, access or maintenance needs justify splitting it. A shared contract library is enough at first.

[Start here](#start-here) · [Inventory](#inventory) · [Architecture](#architecture) · [Sleep diary](#sleep-diary) · [Sensors](#sensors) · [Voice](#voice) · [Evaluation](#evaluation) · [Ordering](#ordering) · [Alternatives](#alternatives)

## Start here

**Common development guidance.** Inspect the repository, its instructions and existing services. Reuse working integrations. If starting empty, implement your assigned offline milestone in a small Python project. Work with synthetic data until local capture is configured. Report the commit or changed files, commands run, test results and any assumptions. Do not infer authorization to place orders, flash hardware, record rooms or actuate the house from this brief.

| Work item | Deliverable | Completion check |
|---|---|---|
| 01 · Replay first | Event schema, synthetic fixtures, versioned inference, timeline API and a tiny viewer | A fresh checkout can replay the example below offline and show the expected answer. Repeated input gives identical intervals. |
| 02 · Voice in parallel | Pair two reference units to a local Home Assistant test instance, then connect a read-only diary intent to the mock API | One question gets one correct response, including an unknown-state response. No real lights need to change. |
| 03 · First room | Tapo stream adapter, motion baseline, camera health and review UI | Empty bassinet, still awake, sleep, pickup and outage fixtures all behave differently. |
| 04 · Sensor comparisons | TI radar adapter, independent CSI collector, second-angle and audio comparisons | Produce a report showing where each channel helps or hurts on the same recorded intervals. |
| 05 · Two rooms, then two homes | Track transfers, test voice coordination and package a reproducible local install | No duplicate nap on handoff. Unplug the WAN and confirm local operation with local sources. |
| 06 · Townhouse | Document wiring, mounting, audio routing and hardware trials with the AV team | Preserve a Josh option while testing the custom alternative. |

**Suggested interface to implement**, not existing commands. Provide `make test`, `make demo` and `make evaluate`. The demo should require no camera, GPU, cloud key or household network. Keep contracts, adapters, inference, voice, scenarios and deployment separate. Write a README, agent instructions, dependency lock, example configuration without secrets and rollback steps. Keep the public repository limited to source, generic documentation and synthetic fixtures. Keep deployment inventories, credentials, actual floor plans, recordings and personal data in private local storage outside Git.

## Inventory

Reference prototype hardware (not a report of any actual household installation):

| Equipment | Role |
|---|---|
| Two [Home Assistant Voice Preview Editions](https://www.home-assistant.io/voice-pe/) | Voice baseline and multiroom arbitration; USB-C power |
| Unix host | Local inference, replay and coordination |
| Tapo C220 | Native RTSP, IR and audio |
| UniFi G6 Instant | 4K comparison through compatible Protect console |
| TI IWR6843ISK | mmWave radar point-cloud measurements |
| Four identical ESP32-C5 development boards | Dual-band Wi-Fi CSI experiments |
| Deferred | Depth, dedicated LiDAR, thermal, more microphones, custom PCB |

**Deployment order.** Bench test, then pilot in one room and an adjacent room. Replicate at a second site only after validation. Keep credentials, actual room maps, calibration and storage local to each deployment.

## Implementation languages

- **Python** for both independently runnable applications; use uv, strict type checking, Pydantic, asyncio, FastAPI and pytest. Native OpenCV/FFmpeg/model runtimes handle heavy computation.
- **Rust** for latency-sensitive ingestion or collectors if profiling demonstrates a need; keep versioned contracts language-neutral.
- **C/C++ / ESP-IDF** for custom ESP32 firmware.
- **TypeScript + React** for an eventual timeline and spatial dashboard.

## Architecture

Each adapter emits timestamped observations. A local process aligns them, estimates context and sleep state, and stores versioned intervals. Home Assistant, voice, a shared display and the dashboard read the same timeline. A dropped sensor must be visible to every consumer.

- **Capture.** Start with FFmpeg or go2rtc for RTSP, one serial reader for radar and a receiver for CSI. Add Frigate if its event or audio features help. Preserve original timestamps and sequence numbers. Record locally only during approved evaluation windows.
- **Timing.** Sync hosts to a common time source. Store UTC plus local monotonic receive time, estimated offset and uncertainty. Camera buffering can exceed clock error. Use a visible moving target in radar range to measure lag before each session. Recheck after reconnection. Flag misalignment instead of interpolating through gaps.
- **Storage.** Start with SQLite and a bounded local file buffer. Keep raw files separate from derived events. Add PostgreSQL or MQTT only if multiple consumers justify them. Record sensor placement, configuration, calibration and model versions with each replay.
- **Interfaces.** Keep device-specific streams behind adapters. Use site, room, device and anonymous track IDs. Keep room occupancy, identity evidence and actual sleep estimates distinct.

Example synthetic observation, with illustrative values only

```json
{
  "schema": 1, "event_id": "demo-cam1-s1-0042", "site": "demo",
  "room": "living", "source": "cam1", "session": "s1", "seq": 42,
  "observed_utc": "2026-01-01T15:04:00Z", "received_mono_ns": 54321000000,
  "time_uncertainty_ms": 180, "track": "t7", "kind": "visual",
  "quality": "usable", "calibration": "living-v1",
  "features": {"context": "held", "eyes": "closed", "relative_motion": 0.07}
}
```

Proposed read-only API

- `GET /v1/status` returns each sensor's latest usable observation, age, loss and health.
- `GET /v1/sleep/current?site=demo` returns state, earliest and latest plausible onset, last observation, confidence or null, evidence, provisional flag and revision.
- `GET /v1/sleep/intervals?site=demo&date=2026-01-01` returns naps, wake windows, gaps and revisions using configured local day boundaries. Support explicit corrections without overwriting source evidence.

## Voice

**Goal.** Match the daily convenience of Josh.ai in two rooms, then decide whether to commission purpose-built hardware. First answer “Which room heard me?” Next ask “Who spoke?” Treat understanding the words as a separate problem.

### Two-room experiment with reference hardware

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

### Can the same Voice PE also sense Wi-Fi motion?

Try this only after establishing stock voice performance. Keep one unit untouched. Save a known-good [firmware](https://github.com/esphome/home-assistant-voice-pe) and recovery procedure. Build a compatible ESPHome version with [ESPectre](https://esphome.io/components/espectre/) on the other. Test restoration first on the bench. The S3 supports 2.4 GHz CSI. Simultaneous voice and CSI on this device remains unverified. [Radio changes](https://espectre.dev/guides/esphome/) can reduce throughput.

Compare stock, custom without CSI, and custom with CSI in matching positions, then swap positions. Measure packet loss, disconnects, heap, resets, wake misses, dropped audio, latency and movement detections during playback. If voice worsens, revert and keep separate C5 nodes. Hardware mic mute must remain effective. Provide an independent visible sensing-off control because Wi-Fi motion detection can continue with microphones muted.

### Permanent installation decision

Preserve Cat6 home runs, PoE capacity, accessible service space and a known playback reference from the audio system for echo cancellation. Coordinate endpoints before walls close. Compare microphone positions away from HVAC and loudspeakers. Keep speaker routing and microphone pickup independently replaceable.

[Josh Nano installation](https://josh.ai/setup/nano) calls for Core, Ethernet and approximately a 1¼-inch cutout. Verify full cavity depth, PoE adapter clearance and faceplate fit with a sample. [Josh's FAQ](https://josh.ai/faq/) documents no open third-party API. Ask the integrator whether supported local beamformed audio or command export exists. A speaker feedback output does not establish microphone access. Preserve the hardware mute. Do not assume reuse or cancel Josh until the noisy-room comparison succeeds. If the PEs fall short, trial a [four-mic XVF3800](https://wiki.seeedstudio.com/respeaker_xvf3800_faq/) before designing smaller hardware. A wider grille may improve array geometry.

## Sleep diary

Routine use should require **zero manual start/stop entries**. Make optional corrections easy. This is a behavioral diary. It cannot establish sleep stages, airway status or safety. Never use it to make decisions about breathing, apnea, SIDS or supervision.

**First replay fixture** — synthetic local times

| Time | Observation | Expected interpretation |
|---|---|---|
| 10:00 | Eyes open, lying still | Awake despite low motion |
| 10:02–10:05 | Held and rocked, face briefly obscured, then persistently closed eyes and little independent motion | Possible onset between 10:02 and 10:05 |
| 10:11–10:12 | Pickup and hallway gap | Preserve gap and transfer evidence. No automatic wake. |
| 10:13 | Consistent track asleep in nursery bassinet | Provisionally join one nap with inferred continuity |
| 10:35 | Asked for duration | “About 30 to 33 minutes, assuming she stayed asleep during the transfer.” |
| 10:39 | Sensor outage, no corroboration | Current state unknown. Report last confirmed time. |
| 10:45–10:47 | Feed resumes with clear awake behavior, sustained for two minutes | Mark awake with onset bounded by the last reliable asleep observation and 10:45. |
| 11:05 | Still awake | Report at least 20 minutes awake and preserve the earlier gap. |

Add counterexamples with a clearly awake interval during transfer, an empty bassinet, a second adult crossing, a sleeping twitch, TV crying sounds, duplicate packets, delayed frames and a long blind interval. A new camera seeing an infant is insufficient by itself to bridge a gap.

**Inference plan**

1. Start with a fixed bassinet region, empty-scene reference, foreground motion and optical flow. Disable auto-tracking during calibration. Use a visibility score for the eyes. A hidden face is missing evidence.
2. Estimate physical context independently — bassinet, held, carried, feeding, transfer or out of view. Estimate behavior — awake, drowsy, likely asleep, asleep, stirring or unknown. Keep a separate sensor-health state.
3. During rocking, track the caregiver's torso and subtract its estimated movement from visible infant landmarks. Compare relative motion with raw flow. Treat head movement, parallax, swaddling and occlusion as error sources.
4. Start with interpretable rules and hysteresis. Compare with a duration-aware probabilistic model using short observation windows and a provisional 1–2 minute confirmation period. Backdate transitions to supported bounds. Track the delay between the event and its confirmation.
5. Only then test heavier models. Candidates include YOLO or RT-DETR for detection, SAM 2 for segmentation, RAFT for flow, YAMNet or BEATs for audio and a temporal video model if enough labels exist. Check infant performance and licensing. Keep generative models out of authoritative timestamps and device control decisions.

The dashboard should show the current estimate, elapsed range, last wake window, daytime total with gaps, timeline by room, supporting observations and a correction control. Avoid precise-looking percentages until calibrated.

## Sensors

**Measure the value of each addition.** Capture channels together where practical, then replay the same episode with different inputs enabled. This lets the team test whether adding radar helps during the very same rocking episode that fooled the camera.

### Cameras and audio

- Start with the 4 MP Tapo C220. Create a local camera account, test RTSP on the Unix host, verify infrared focus and reconnect after a power cycle. Compare full resolution for eye detail with a lower resolution stream for continuous motion. Lock framing and store labeled regions for the bassinet and chair.
- Test the 4K G6 Instant through UniFi Protect and its exported stream. Verify the feed in a local client before integrating. Keep the camera adapter identical downstream. A local Unix host handles inference regardless of the recorder. If a site lacks Protect, begin with Tapo and radar. See [ordering](#ordering) for the two-angle fallback.
- First compare cameras from the same position. Then place one facing the chair and one off-axis to catch a face turned toward the caregiver. Check nighttime glare and infrared interference. Test a second angle in one room before moving a camera to the next room for handoffs.
- If enabled separately, use short local audio windows to detect crying, adult speech and background playback. Compare a simple sound detector with an audio classifier. A quiet room says little about wakefulness. A cry on television should not end a nap. Avoid retaining conversations. Do not assume that the voice satellites provide continuous room audio.

**Handoffs.** Map the bedroom, living room, nursery and connecting doors. Associate observations using exit and entry times, feasible routes, caregiver continuity, carry posture and visibility. Prefer anonymous short-lived tracks. Treat a handoff between adults as a distinct event. When tracks conflict, retain both hypotheses or mark unknown. Supply reasons for every joined or split interval.

### Millimeter-wave radar

Place one TI IWR6843ISK on a stable mount with a clear view of a defined zone. Record mounting height, orientation and boundaries. Start with the supported point-cloud demo, record the firmware and configuration, and decode the matching serial frame header and type-length-value records. Log frame counts, dropped frames, position and radial velocity where available. Transform the points into room coordinates using measured landmarks. Confirm axis directions with a person walking a known path.

Compare an empty room, fan, rocking chair, moving adult next to a stationary bassinet and a pickup. Estimate activity inside and outside the zone separately. Radar can help distinguish a passerby from movement near the bassinet. A caregiver and baby may occupy the same radar resolution cell. Treat this as ambiguous. Keep raw ADC capture and physiological research out of the first build.

### Wi-Fi channel state information

CSI describes how a received packet changed across radio subcarriers. Movement alters reflected paths. This makes room activity a useful first target. A single disturbed link gives weak evidence about who moved.

1. Start with [Espressif's examples](https://github.com/espressif/esp-csi). Configure one C5 sender and three receivers on a fixed channel, with paths across the chair, doorway and room perimeter. Log antenna orientation and placement. Run matched 2.4 GHz and 5 GHz sessions separately.
2. Capture packet IDs, time, channel, bandwidth, RSSI, subcarrier layout, CSI samples and loss. Forward bounded batches to Unix. Check that the telemetry itself does not dominate radio traffic. Store raw samples only for agreed experiments.
3. Establish a quiet baseline per link. Mask invalid samples, normalize amplitudes and compute rolling variance and changes across links. Compare against RSSI alone. Test walking, still occupancy, adjacent-room motion, doors, pets, fans and active streaming. Recalibrate after moving furniture or a node.
4. Compare ESPectre's motion output with the baseline. Evaluate [RuView](https://github.com/ruvnet/RuView) as an optional implementation. Verify the target chip, band, packet format and licensing at a pinned revision. Write our own adapter if needed. Preserve raw measurements independently of any dashboard.
5. Investigate ESP-CRAB only if differential phase would address a measured failure. Its receivers share a clock to compare the same transmission. Timestamp alignment on independent boards cannot recreate that hardware relationship.

The first useful household result is a room activity timeline. Add opt-in personal device presence later. Do not claim individual recognition, sleep, breathing or pulse from ordinary Wi-Fi motion scores.

### LiDAR, stereo depth and thermal

| Question | Experiment | Decision criterion |
|---|---|---|
| Where are the doors and sensor fields? | If available, use a LiDAR-equipped phone or tablet for a one-time survey. Measure a reference distance, align camera and radar coordinates to landmarks, then draw zones and doorways on a floor plan. | Start with a measured 2D plan. Keep the scan if it improves calibration or placement. A live 3D viewer can wait. |
| Is motion toward the camera being confused with rocking? | Borrow a stereo depth camera, verify minimum range, align depth to RGB and compare caregiver and infant motion in 3D. Check missing depth in low light and interference with infrared cameras. | Retain if it reduces visible, held-baby errors beyond two RGB/IR views on held-out sessions. An occluded face remains occluded. |
| Is low light still defeating the cameras? | Compare a thermal view with ordinary infrared video in the same scene. | Proceed only for a defined visibility problem. Avoid physiological interpretations. |

### Later household applications and custom hardware

Prioritize anonymous room occupancy, quiet zones, room-to-room continuity and contextual voice replies. With opt-in participation, explore activity summaries, exercise repetitions, sitting time or reading versus screen time. Test each with separate labels. Leave ambiguous activities unclassified. Avoid long-lived identity histories by default.

If the pilot warrants permanent nodes, design a small KiCad carrier around a C5 module. Preserve antenna clearance. Prototype USB-C power, a status indicator, a button, a movement sensor for recalibration, optional environmental sensors and an expansion connector. Consider a separate PoE design for the permanent installation. Order a small assembled batch, print a serviceable enclosure and retest radio performance inside it. Keep microphone geometry and audio processing independently replaceable until the far-field tests settle placement.

## Evaluation

**Initial pilot.** Run the two offline demos, then operate stock voice in two rooms and capture one camera baseline. Add radar, a second angle, optional audio and CSI as equipment arrives. Verify that each adapter reports outages. Run the first joint diary query against replay before enabling live answers.

**Evaluation review.** Collect a small set of caregiver-reviewed transitions across day, darkness, feeding, rocking, carrier use, transfers and still wakefulness. Label earliest and latest plausible transition times, including disagreements. Reserve whole days for evaluation so adjacent video frames cannot leak into training. Keep manual review separate from ordinary use.

| Report | What to measure |
|---|---|
| Sleep and wake | Missed and false naps, false wakes per hour, median and p95 onset and wake error, time to confirmation, daily duration error, wake-window error |
| Uncertainty | Fraction unknown, duration of blind gaps, width of onset ranges and how often they contain reviewed times. Report errors alongside coverage so abstaining cannot win by itself. |
| Transfers | Incorrect merges and splits per transfer, wrong-room assignments and recovery after a gap |
| Added sensor value | Compare camera alone, radar alone, both, then each optional input. Report paired differences, episode counts, compute, dropped frames and setup effort by scenario. |
| Voice | Compare stock and modified firmware, quiet and noisy rooms, single and overlapping wakes. Record completed requests, errors by stage and response latency. |

**Decision rule.** A proposed first goal is an onset and wake estimate within five minutes of the reviewed interval for most visible naps. Report the actual proportion and sample size. Reject apparent improvements that depend on hiding difficult intervals. Keep the smallest combination that reliably improves the common errors. The earlier numerical guesses about depth gains are unvalidated. No accuracy claim is part of this handoff.

**Later phases.** Decide on custom hardware after reviewing failures. Repeat the winning setup at a second site with fresh calibration. Decide any permanent wiring before construction closes walls.

### Privacy and failure behavior

- Keep processing local by default. Agree on rooms and capture windows with household members and caregivers. Provide clear recording indicators, guest mode, independent voice and sensing controls, and a way to delete data. Exclude private areas by default.
- Default to no persisted raw audio or video. For approved trials, propose a 24-hour rolling buffer with automatic deletion and an explicit expiry on selected clips. Apply deletion to derived identity records and backups. Restrict access by site and role. Test deletion and mute behavior.
- Keep streams and credentials off public endpoints. Use synthetic fixtures in CI. Exclude household media, tokens and identifying room maps from agent prompts and logs. Treat a shared display as visible to guests.
- On restart, mark old observations stale. On clock drift, suspend joins. On ambiguous commands, clarify. On lost connectivity, retain local functions and avoid replaying old commands when the network returns.

## Ordering

Reference bill of materials for an initial prototype. Prices are historical estimates, not current quotes or statements of ownership. Verify revisions, availability and compatibility before buying.

- 1 × [TP-Link Tapo C220](https://www.bhphotovideo.com/c/product/1817015-REG/tp_link_tapo_c220_pan_tilt_wifi.html) — $29.99 estimate. Native RTSP.
- 1 × [UniFi G6 Instant](https://www.bhphotovideo.com/c/product/1891069-REG/ubiquiti_networks_uvc_g6_ins_w_us_unifi_g6_instant_4k.html) — $209 estimate. Plan on Protect for video export; a second Tapo is a useful alternative.
- 1 × [Texas Instruments IWR6843ISK](https://www.mouser.com/en/ProductDetail/595-IWR6843ISK) — $289 estimate. Start with point clouds; defer raw ADC capture hardware.
- 4 × [ESP32-C5-DevKitC-1-N8R8](https://www.mouser.com/c/?q=ESP32-C5-DevKitC-1-N8R8). One transmitter and three receivers; test both bands separately. Verify board revision and connector.
- 2 × Home Assistant Voice Preview Editions for stock voice trials.
- Matching USB data cables, 5 V power supplies and safe mounts for the development boards. Follow manufacturer power requirements and keep cords and hardware out of children's reach.
- Optional fallback: [ESP32-S3-DevKitC-1-N32R16V](https://www.mouser.com/en/ProductDetail/Espressif-Systems/ESP32-S3-DevKitC-1-N32R16V), with matching data cables and verified firmware settings.

## Alternatives

| Alternative | Decision and reason |
|---|---|
| [Reolink E1 Zoom 4K](https://reolink.com/us/product/e1-zoom/) | $109.99 when checked. Direct RTSP and 3× optical zoom. Revisit if eye detail is inadequate. Verify 8MP version and delivery. |
| [Axis M4218-LV](https://www.bhphotovideo.com/c/product/1776755-REG/axis_communications_02679_001_m4218_lv_m42_series_8mp.html) | Wired PoE, adjustable optics. Consider for permanent installation with at least 1.5 m focus distance. |
| [UniFi NVR Instant](https://store.ui.com/us/en/products/unvr-instant) plus drive or CloudKey+ SSD | Only if a deployment needs local Protect. |
| [Inland ESP32-WROOM](https://www.microcenter.com/product/704601/inland-esp32-wroom-core-board-with-usb-c-wifi-bluetooth-dual-core-microcontroller-for-arduino) | $7.99 historical estimate for basic CSI. C6 also considered, but lacks C5 dual-band flexibility. |
| [AtomS3R](https://shop.m5stack.com/products/atoms3r-dev-kit) and [ToughC5](https://shop.m5stack.com/products/m5stack-toughc5-iot-dev-kit-esp32-c5) | Compact enclosed S3 versus a larger enclosed C5. Consider for packaging trials. |
| [ESP-CRAB](https://github.com/espressif/esp-csi/tree/master/examples/esp-crab) | Specialized shared-clock C5 hardware. Independent dev boards cannot reproduce that feature through firmware alone. No assembled kit verified. |
| Stereo depth, LiDAR, thermal and UWB | Revisit after measuring errors. Depth may help separate caregiver movement. A second viewing angle may help more with occlusion. |
| [Josh Nano](https://josh.ai/setup/nano), [ReSpeaker XVF3800](https://wiki.seeedstudio.com/respeaker_xvf3800_faq/) and two [Home Assistant Voice units](https://www.home-assistant.io/voice-pe/) | Use stock Voice PE units first. Preserve Cat6, PoE and speaker reference audio. Compare far-field pickup under music and TV noise. Josh microphone audio export remains unverified. |
| Custom C5 circuit board and enclosure | After trials, consider USB-C or PoE, environmental sensors, movement detection for recalibration and a separate microphone array with physical mute. |

Technical references — [Espressif CSI](https://github.com/espressif/esp-csi) · [RuView](https://github.com/ruvnet/RuView) · [Frigate camera configuration](https://docs.frigate.video/configuration/camera_specific/) · [CPSC cord guidance](https://www.cpsc.gov/s3fs-public/5066.pdf)


### Additional options discussed

- The wider Reolink E1 Outdoor was declined. Prioritize the small indoor cameras. A second identical Tapo makes a useful control if a local Protect path is unavailable.
- The initial six-board S3 proposal allowed spares. Four C5s are the current proposed experiment. Extra memory on an S3 alone does not establish better sensing. The enclosed AtomS3R offers a display for placement feedback and an IMU for detecting bumps.

### Research and code to inspect

- [Nightlight](https://github.com/adnanakil/nightlight) for sleep diary ideas, [Sextant](https://github.com/davidcoulson/sextant) for room attribution and [Xiaomi MiLoCo](https://github.com/XiaoMi/xiaomi-miloco) for visual home context. Evaluate implementations against the same fixtures before reuse.
- [Infant sleep classification from crib video](https://openaccess.thecvf.com/content/WACV2025W/CV4Small/papers/Moezzi_Classification_of_Infant_Sleep-Wake_States_from_Natural_Overnight_In-Crib_Sleep_WACVW_2025_paper.pdf) is a useful baseline. In-crib overnight performance may change substantially for a younger infant sleeping in someone's arms.
- [Neonatal movement detection](https://link.springer.com/article/10.1186/s12887-024-05238-4) addresses motion. A published [multisensor study protocol](https://www.frontiersin.org/journals/digital-health/articles/10.3389/fdgth.2026.1970306/full) describes planned evaluation. Neither establishes the incremental sleep accuracy of depth in this home.

**First integration review.** Show two independently passing demos, a single combined question, the same question during a sensor outage and a replay where a likely speaker gives an unintelligible command. Bring the test output and the remaining hardware blockers.
