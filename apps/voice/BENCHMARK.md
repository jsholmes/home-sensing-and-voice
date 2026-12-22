# Voice benchmark

Turns a trace of voice turns into a report against the [acceptance targets](../../VISION.md). These commands need no key, microphone or outside network.

```sh
make replay-voice   # the committed synthetic trace, identical output every time
make bench-voice    # 120 turns through the real bridge with a fake provider and planned faults
```

The replay output is committed as the [example report](fixtures/example-report.md). Its numbers are invented to exercise many kinds of failure. `make bench-voice` writes its trace to the ignored `artifacts/` folder.

| Evidence | What it can show | What it cannot show |
|---|---|---|
| `synthetic` | The report handles a case correctly | Anything about a device |
| `loopback` | Bridge overhead and recovery after a failed turn | Provider speed, Home Assistant, the satellite or playback |
| `physical` | Times at the speaker, from a recording of the room | Conditions that were not tested |

## Trace format

One JSON object per line. [voice_trace.py](voice_trace.py) defines and validates it. [voice-trace.schema.json](../../contracts/v1/voice-trace.schema.json) is generated from that file by `benchmark.py schema`, and a test fails if they differ. The schema covers the shape of each record. The parser adds rules about order, clocks and fields that go together, so validate with `benchmark.py replay`.

| Record | Purpose |
|---|---|
| `run` | First line. Evidence type, planned attempts, versions, named clocks and optional device hours of listening |
| `turn` | Written before the attempt. Ordinal ID, `cold` or `warm`, and the targets it exercises |
| `event` | Something that happened, on one named clock, in monotonic milliseconds |
| `outcome` | `ok`, or `failed` with a reason. Optional cost, marked `estimated` or `observed` |
| `false_wake` | A wake that nobody asked for |

**Clocks.** Each clock is `acoustic` or `server`. Playback events need an acoustic clock and provider events need a server clock, so an API response cannot be recorded as playback. The report subtracts times only when both come from the same clock. Names are `mic`, `bridge` or `host` with an optional number. Use a new number after a reboot and for each recording. Recorder and server clocks are never combined.

**Acoustic events.** `wake_end`, `cue_start`, `request_end`, `filler_start`, `answer_start`, `action_confirmed`, `failure_cue_start`, `interrupt_start`, `output_halted`. `answer_start` is the first sound of the useful answer. "Let me check" is `filler_start`.

**Server events.** `input_end`, `provider_first_audio`, `provider_done`, `first_chunk`, `cancel_sent`, `provider_stopped`. A provider stop requires a preceding cancellation. Compare them on one server clock only. Use [matched comparisons](COMPARISON.md) to report this separately from acoustic stopping.

**Private data.** Unknown fields are rejected and there is no free text field. The parser reports a line number and never repeats the line. Version strings are the one place a person chooses the words, so check them before sharing.

## How turns are counted

- Every `turn` counts as an attempt. The file is rejected if the number of turns differs from the plan on the `run` line.
- A turn without an outcome fails as `no_outcome`. In a trace with an acoustic clock, an `ok` turn still fails as `failure_cue` if the cue played, `no_playback` if a reply was not heard, `not_halted` if an interruption did not stop the output, or `premature` if the reply began before the request ended.
- The time to a failed turn's reply stays out of the median, so a fast wrong answer cannot improve it. It is listed under failed turns. A wake cue or a halt that was heard still counts if the answer later failed.
- Within target divides by all attempts. Read it with the median and p95, which cover measured attempts only.
- p95 uses the nearest rank. It is the slowest measured attempt below 20 samples.
- A silent failure had neither a reply nor a failure cue. A missed wake is counted under wakes recognized instead. A wake counts as recognized only if the satellite made a sound. Record `wake_missed` when you know it did not wake.
- Cold and warm are never pooled. **Cold** is the first turn after the bridge and satellite restart. In a loopback run it is only a new `Bridge` object in the same process. The current bridge opens a provider session for every turn, so warm does not mean a warm provider connection.

**Sample sizes.** The report's 95% interval stays above 99% success only after 381 turns with no failure, for cold and warm separately. For false wakes, about 72 device-hours with none are needed to support under one per device-day, using a one-sided 95% bound. Twenty turns are enough to find problems, not to confirm a target.

## Physical test protocol

This needs an operator, an approved satellite and consent. CI never runs it. Check current provider prices and set a spending limit first, because each turn is billed.

**Consent**

1. Tell everyone who could be heard what is recorded, where it is kept, who will listen and when it is deleted. Get a yes from each adult, and from a parent or guardian for any child. Anyone can stop the session, and that recording is then deleted.
2. Put a visible sign or light at the room entrance while recording. Stop if someone who has not agreed comes in.
3. Record on a device you control, with cloud sync off, in a folder outside this repository. Delete the recording within 24 hours. Ask nothing personal. Use simulated actions.
4. Home Assistant and the provider may keep their own copies. Check those settings and mention them when asking for consent.

**Setup**

1. Place one recorder where it hears both the talker and the satellite's speaker. One recorder gives one clock. Record 16-bit mono WAV. Sound takes about 3 ms per meter, so note the distances and include them in `uncertainty_ms`.
2. Play the requests from a separate speaker at a fixed level and position if possible. Synthetic speech makes runs comparable and avoids recording anyone's voice on purpose.
3. Write the `run` line and every `turn` line before starting. Mix the targets: cold and warm, room readings, simulated actions, interruptions, follow-ups and an unavailable sensor.

**Run**

1. Restart the bridge and satellite before each cold turn.
2. Attempt every planned turn once, in order. Wait up to 20 seconds for a reply. Do not repeat or drop a failure.
3. Leave the satellite listening in ordinary room sound for a known time to count false wakes. Set `listen_hours` to hours multiplied by devices.

**Label**

1. List the sounds. Choose a threshold above a silent part of the recording. Sounds less than `--gap-ms` apart are joined, 50 ms by default. Keep it well below the gap you want to measure, or a quick cue merges into the wake phrase. Natural speech will split into several sounds.

   ```sh
   .venv/bin/python apps/voice/benchmark.py onsets /private/example/session.wav --threshold-db -45
   ```

2. Listen to each turn and write the matching events. The tool finds loud and quiet, and cannot tell a voice from a door. It uses 10 ms windows, so `uncertainty_ms` is at least 10.
3. Leave an event out if you cannot place it. Never fill it in from server logs. A missing start leaves the attempt unmeasured. A missing reply on an `ok` turn counts as `no_playback`.
4. Have a second person label ten turns without seeing the first labels. Raise `uncertainty_ms` to the largest difference.
5. Run `benchmark.py replay` on the trace. Before sharing a report, check the versions and confirm it holds no names, rooms, addresses or device IDs.

## Known limits

- No physical run has been made with this harness. It says nothing yet about whether any target is met.
- The bridge does not write traces. The loopback run observes it from outside, so provider first audio is not available until streaming exists.
- Labels are made by hand. Quiet speech and overlapping sounds need judgment.
- Speech quality, wrong-room replies and speaker identity are not scored.

## Rollback

Revert the change that added these files. Nothing in the bridge imports them.
