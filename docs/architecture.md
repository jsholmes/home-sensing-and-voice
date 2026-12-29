# Architecture

Run voice and sensing as separate processes on a local Unix host. Begin with one host per site and independent configurations. Check the actual OS, CPU architecture, accelerator support, available memory, storage and USB proximity before picking containers. Benchmark speech while processing video. If transcription latency spikes, bound the video queue and drop stale frames before adding compute.

## Paired voice and Home Assistant

The opt-in [household extension](../apps/voice/NATIVE_ASSIST.md) separates the voice session from local authority. The bridge sends typed, bounded requests over a turn-specific authenticated channel. The adapter queries current HA state, resolves every target, selects native Assist intents or fixed services and checks the result. A separate administrator form handles consequential actions. Sensor history can inform a response without creating ongoing triggers or a second microphone subscription. Keep diary inferences and speaker hypotheses outside the permission decision.

## Implementation languages

- **Python** for both independently runnable applications. Use uv, strict type checking, Pydantic, asyncio, FastAPI and pytest. Native OpenCV/FFmpeg/model runtimes handle heavy computation.
- **Rust** for latency-sensitive ingestion or collectors if profiling demonstrates a need. Keep versioned contracts language-neutral.
- **C/C++ / ESP-IDF** for custom ESP32 firmware.
- **TypeScript + React** for an eventual timeline and spatial dashboard.

## Observation pipeline

Each adapter emits timestamped observations. A local process aligns them, estimates context and sleep state, and stores versioned intervals. The [private behavioral replay](behavior.md) is isolated from shared consumers. Never publish its evidence or estimates to voice, shared displays, MQTT or Home Assistant. A dropped sensor must be visible to every consumer.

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

The [synthetic replay](../apps/sensing/README.md) implements current diary and occupancy views with a small status endpoint. Historical intervals, loss metrics and real adapters remain proposals.

Proposed full read-only API

- `GET /v1/status` returns each sensor's latest usable observation, age, loss and health.
- `GET /v1/sleep/current?site=demo` returns state, earliest and latest plausible onset, last observation, confidence or null, evidence, provisional flag and revision.
- `GET /v1/sleep/intervals?site=demo&date=2026-01-01` returns naps, wake windows, gaps and revisions using configured local day boundaries. Keep manual corrections in a separate authenticated write path with a revision history.

## Contract for the joint demo

Voice reads the current sleep estimate locally with a bounded timeout. General room context is a separate, optional [query](voice.md#bringing-sensing-into-the-conversation). Restrict the diary to authorized callers and use a private response unless sharing is enabled. Never send a raw frame to answer a duration question.

In the [transfer example](sensing.md#sleep-diary), a response at 10:35 local time might look like this for a synthetic UTC site.

```json
{
  "schema": 1, "site": "demo", "revision": 3,
  "as_of": "2026-01-01T10:35:00Z", "state": "likely_asleep",
  "onset_earliest": "2026-01-01T10:02:00Z",
  "onset_latest": "2026-01-01T10:05:00Z",
  "last_observed": "2026-01-01T10:34:58Z",
  "expires_at": "2026-01-01T10:35:08Z",
  "gaps": [{"start": "2026-01-01T10:11:00Z", "end": "2026-01-01T10:12:00Z"}],
  "evidence": ["visible_before_transfer", "consistent_track_after_transfer"],
  "continuity": "inferred", "provisional": true, "confidence": null
}
```

Use the latest plausible onset for the shortest duration and the earliest for the longest. A gap makes that range conditional on continuity. After expiry, request a fresh result. If unavailable, stop counting and report the last observation. Set freshness per source after measuring latency. Compare monotonic times only within a single host boot. Deduplicate on source, session and sequence number. Keep event time and arrival time for replay.

### Privacy and failure behavior

- Keep processing local by default. Agree on rooms and capture windows with household members and caregivers. Provide clear recording indicators, guest mode, independent voice and sensing controls, and a way to delete data. Exclude private areas by default.
- Default to no persisted raw audio or video. For approved trials, propose a 24-hour rolling buffer with automatic deletion and an explicit expiry on selected clips. Apply deletion to derived identity records and backups. Restrict access by site and role. Test deletion and mute behavior.
- Keep streams and credentials off public endpoints. Use synthetic fixtures in CI. Exclude household media, tokens and identifying room maps from agent prompts and logs. Treat a shared display as visible to guests.
- On restart, mark old observations stale. On clock drift, suspend joins. On ambiguous commands, clarify. On lost connectivity, retain local functions and avoid replaying old commands when the network returns.

Check storage at every layer, including camera cards, recorders, voice diagnostics, backups and model logs. Configure any Protect recorder separately. A local inference service cannot enforce another device's retention. A household-wide privacy switch must also disable camera microphones and independent radio sensors when requested.

[Project overview](../README.md)
