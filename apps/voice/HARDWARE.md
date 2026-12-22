# Keep a stock Voice PE as the reference

**Current decision — keep stock.** No paired acoustic measurements exist yet. We can overlap connection setup in software. We have not shown that changing the satellite would fix a slow or silent turn. Leave the reference unit on its supported firmware.

## Prepare recovery first

1. Before any approved trial, privately note firmware, Home Assistant, assistant selection, wake word, mute and volume settings. Preserve the previous working assistant and the stock reference. Verify it can still give a harmless local answer. Stop if this baseline fails.
2. To undo a software trial, select the previous assistant again, verify the local answer, then stop the experimental bridge. Remove only dedicated trial entries if needed. See [pilot rollback](REALTIME.md). No firmware change is required.
3. If a separate test unit will not boot, stop the trial. Only with separate owner approval, use a USB-C **data** cable and the manufacturer's [normal reinstall procedure](https://support.nabucasa.com/hc/en-us/articles/25800241218717-Reinstalling-the-firmware-on-Home-Assistant-Voice-Preview-Edition). Confirm the target unit. Reinstallation can change versions. [Bootloader recovery](https://support.nabucasa.com/hc/en-us/articles/25800285426589-Reinstalling-the-firmware-on-Home-Assistant-Voice-Preview-Edition-from-bootloader-mode) erases device data and needs explicit approval for that loss. Plan to [onboard again](https://voice-pe.home-assistant.io/). Recheck mute, wake, cue, local answer and volume before reuse.

## Where a turn can stall

| Stage | Stock path and evidence to collect |
|---|---|
| Capture | The [Voice PE hardware](https://www.home-assistant.io/voice-pe/) pairs two microphones with XMOS echo cancellation, stationary noise removal and automatic gain control. Test local wake and the physical mute switch. Compare quiet speech with speech during playback, holding distance and level fixed. DSP support alone cannot demonstrate barge-in. |
| Transport | The [stock ESPHome satellite](https://github.com/esphome/home-assistant-voice-pe) communicates with Home Assistant over Wi-Fi. Home Assistant is the Wyoming client. In the [current pipeline](STREAMING.md#compatibility-and-rollback), device context arrives after audio capture. The bridge checks pairing before submitting audio. Measure speech end, input end and first provider audio on their respective clocks. |
| Playback | A complete validated response passes through synthesis, Home Assistant playback and speaker buffers. Keep the same audio output and volume. The internal speaker and external audio output are separate conditions. A first chunk at the client cannot establish the first useful sound. |
| Interruption | Label speech onset and the last sound of the previous answer on one recorder. Separately check cancellation and provider stop on one server clock. A local queue flush cannot establish that downstream buffers emptied. |

## Compare one change at a time

First isolate the backend with [the streaming experiment](STREAMING.md). If an approved stock run repeatedly misses [the targets](../../VISION.md) after server delays improve, investigate the remaining path. A separate development satellite with a controllable capture and playback queue can test transport and cancellation. A different microphone or audio processor can test wake and echo problems. Never repurpose the reference to do this.

Use the [consented protocol](BENCHMARK.md#physical-test-protocol) for each condition. Pre-register the same prompt, simulated outcome, noise, distance and interruption point by turn ID. Alternate endpoint order between blocks. Preserve failures. Keep private recordings and labels out of Git. For each matched pair run

```sh
.venv/bin/python apps/voice/hardware_gate.py /private/example/stock.jsonl /private/example/candidate.jsonl
```

The report requires two v1 traces labelled physical, a changed endpoint or firmware, matching backend versions, the same ordered turn plan and equal listening exposure. It cannot verify the labels or the room setup. Missing exposure on both sides leaves false wakes unmeasured. Use the individual benchmark reports to inspect failure reasons and server timing. Never subtract clocks across devices.

Keep stock if there are missing conditions, few samples, differences within labelling uncertainty, slower tail latency, new silent or duplicate replies, worse wake reliability or a loss of hardware mute or recovery. Review [sample requirements](BENCHMARK.md#how-turns-are-counted) before claiming a target. Only propose a change after repeatable improvements at the speaker, cold and warm, with the other targets preserved. A person reviews the evidence and any tradeoffs. This comparison cannot authorize recording, purchases, flashing or deployment.
