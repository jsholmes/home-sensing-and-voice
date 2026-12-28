# Sensing

## Sleep diary

Routine use should require **zero manual start/stop entries**. Make optional corrections easy. This is a behavioral diary. It cannot establish sleep stages, airway status or safety. Never use it to make decisions about breathing, apnea, SIDS or supervision.

The [behavioral replay](behavior.md) adds an independent pixel and interval experiment with apparent feeding activity and method separate from support. It uses synthetic mechanical shapes. The legacy fixture below remains separate.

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
2. Estimate physical context independently — bassinet, held, carried, transfer or out of view. Estimate apparent feeding separately. Estimate behavior — awake, drowsy, likely asleep, asleep, stirring or unknown. Keep a separate sensor-health state.
3. During rocking, track the caregiver's torso and subtract its estimated movement from visible infant landmarks. Compare relative motion with raw flow. Treat head movement, parallax, swaddling and occlusion as error sources.
4. Start with interpretable rules and hysteresis. Compare with a duration-aware probabilistic model using short observation windows and a provisional 1–2 minute confirmation period. Backdate transitions to supported bounds. Track the delay between the event and its confirmation.
5. Only then test heavier models. Candidates include YOLO or RT-DETR for detection, SAM 2 for segmentation, RAFT for flow, YAMNet or BEATs for audio and a temporal video model if enough labels exist. Check infant performance and licensing. Keep generative models out of authoritative timestamps and device control decisions.

The dashboard should show the current estimate, elapsed range, last wake window, daytime total with gaps, timeline by room, supporting observations and a correction control. Avoid precise-looking percentages until calibrated.

### What to validate before training

First verify that reviewers can see the evidence the model would need. Sample daylight, darkness and rocking. Record whether the eyes are visible and how often a second angle resolves an ambiguous first view. If both views are blocked, report the gap. Compare reviewers on a small overlapping set and keep uncertain labels. Oversample transitions for debugging but include entire sessions for unbiased error rates.

Keep physical context, visibility, behavior and sensor health separate. Carry forward an interval hypothesis during a short gap without claiming current observation. Use a fresh observation to resume or revise the interval. After a long gap, bound a wake onset only when the evidence supports a single transition. Otherwise preserve separate intervals and a lower bound for the current wake window.

## Sensors

**Measure the value of each addition.** Capture channels together where practical, then replay the same episode with different inputs enabled. This lets the team test whether adding radar helps during the very same rocking episode that fooled the camera.

### Cameras and audio

- Start with the Reolink E331 in a fixed pose. Use the [camera trial](camera-trial.md) for local RTSP checks and matched comparisons. Lock framing and label regions for the sleep space and chair. Use a distinct stream ID for each lens and share a device ID for correlated failures.
- Keep the G6 Instant optional. Verify a local Protect export before testing it with the same downstream adapter. See [hardware](hardware.md).
- First compare cameras from the same position. Then place one facing the chair and one off-axis to catch a face turned toward the caregiver. Check nighttime glare and infrared interference. Test a second angle in one room before moving a camera to the next room for handoffs.
- If enabled separately, use short local audio windows to detect crying, adult speech and background playback. Compare a simple sound detector with an audio classifier. A quiet room says little about wakefulness. A cry on television should not end a nap. Avoid retaining conversations. Do not assume that the voice satellites provide continuous room audio.

**Handoffs.** Map the bedroom, living room, nursery and connecting doors. Associate observations using exit and entry times, feasible routes, caregiver continuity, carry posture and visibility. Prefer anonymous short-lived tracks. Treat a handoff between adults as a distinct event. When tracks conflict, retain both hypotheses or mark unknown. Supply reasons for every joined or split interval.

### Millimeter-wave radar

After checking [mount geometry](hardware.md#radar-placement), place one compatible TI evaluation board on a stable mount with a clear view of a defined zone. Record mounting height, orientation and boundaries. Start with the supported point-cloud demo, record the firmware and configuration, and decode the matching serial frame header and type-length-value records. Log frame counts, dropped frames, position and radial velocity where available. Transform the points into room coordinates using measured landmarks. Confirm axis directions with a person walking a known path.

Compare an empty room, fan, rocking chair, moving adult next to a stationary bassinet and a pickup. Estimate activity inside and outside the zone separately. Radar can help distinguish a passerby from movement near the bassinet. A caregiver and baby may occupy the same radar resolution cell. Treat this as ambiguous. Keep raw ADC capture and physiological research out of the first build.

### Wi-Fi channel state information

CSI describes how a received packet changed across radio subcarriers. Movement alters reflected paths. This makes room activity a useful first target. A single disturbed link gives weak evidence about who moved.

Start with a dedicated C5 running [ESPectre](https://esphome.io/components/espectre/) under ESP-IDF against the existing access point. Measure motion from a single link while the room is empty, during a walk and with a person sitting still. Check that the recorder marks a missing node offline. A binary motion event cannot replace raw channel measurements.

For the separate multi-link experiment, use custom firmware.

1. Start with [Espressif's examples](https://github.com/espressif/esp-csi). Configure one C5 sender and three receivers on a fixed channel, with paths across the chair, doorway and room perimeter. Log antenna orientation and placement. First verify usable CSI on 2.4 GHz. Validate 5 GHz packet count, layout and channel selection with the pinned toolchain before comparing separate sessions.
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

[Project overview](../README.md)
