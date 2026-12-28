# Camera trial

Which views preserve useful detail through stillness, motion and partial
occlusion? Start with the [commissioning sequence](commissioning.md) and a
moving target. Sleep and wake comparisons require separate approval and
reviewed labels. All physical results remain to be measured.

First run the [synthetic camera bench](camera-bench.md) and inspect its report. Its timings describe local processing. Keep all physical checks below open until measured.

## Candidates

Use one of each camera. These are advertised limits. Measure each local feed
on the exact hardware and firmware under test.

| Model | Advertised video | Role |
|---|---|---|
| [Reolink E331](https://reolink.com/us/product/e331/) | 2880 × 1616, up to 20 fps | Fixed baseline. Compare local main and substreams |
| [Tapo C120](https://www.tp-link.com/us/home-networking/cloud-camera/tapo-c120/) | 2560 × 1440, up to 20 fps | Fixed comparison and second angle. Test 940 nm only when available on the [specific revision](https://www.tp-link.com/us/home-networking/cloud-camera/tapo-c120/fb01/) |
| [Tapo C246D](https://www.tp-link.com/us/home-networking/cloud-camera/tapo-c246d/) | Two 2304 × 1296 views, 15 fps | Fixed overview plus motorized telephoto. Test simultaneous local feeds |

Track the C246D lenses separately under a single device ID. They share power,
connectivity and most obstructions. Do not count them as stereo depth or
independent evidence of identity.

## Acceptance checklist

- [ ] **Bench first.** Use a moving target and resolution chart. Record firmware, lens, codec, delivered frame rate, timestamps, bitrate, decode cost and local latency. Test startup, power cycle, Wi-Fi interruption and overnight recovery with WAN blocked after setup. Log gaps as unknown. Keep credentials outside Git and redact URLs in logs.
- [ ] **Check the C246D explicitly.** [TP-Link](https://www.tp-link.com/us/support/faq/2680/) documents wide RTSP paths `/stream1` and `/stream2`, telephoto `/stream6` and `/stream7` (high and low respectively). ONVIF exposes only the wide view. Open both high streams together, verify distinct images and check for dropped frames, skew and reconnects. If necessary try low wide plus high telephoto. Verify pan control separately before designing automated tracking.
- [ ] **Compare optics.** Start with fixed framing from nearby positions. Measure pixels across the same target, focus, exposure, motion blur, glare and usable detail in daylight and darkness. Test each IR emitter alone and then together. Disable white spotlights, sirens and tracking. Change distance and zoom separately. Follow [mounting precautions](hardware.md#camera-choice).
- [ ] **Replay the same intervals.** Use approved local samples with audio off by default. Include quiet wakefulness, twitches, rocking, contact naps, occlusion, empty space, transfers and outages. Use independent review labels with uncertain intervals marked. Keep raw data private. Compare 1, 2, 5, 10 and 15 fps, plus 20 where native. Use timestamps, skip unsupported rates and avoid upsampling. A [10 Hz laboratory study](https://www.mdpi.com/1424-8220/19/5/1075) motivates testing lower rates. It does not validate this setup.
- [ ] **Change one variable at a time.** Compare fixed versus tracking with camera movement flagged. Add a genuinely different angle, then test cross-room continuity separately. On synchronized intervals compare vision alone, vision plus ODS radar, vision plus C5 CSI and all three. Evaluate optional audio separately. Keep voice functional during sensing outages.
- [ ] **Report the decision.** For each condition report sample size, missed wakes, false wakes per hour, onset and wake timing error, unknown fraction, outage duration and compute load. Compare held-out days using the [roadmap](roadmap.md#evaluation). Select a default and document where a second angle or optical zoom pays off before replicating elsewhere.

## Deferred options

The [Reolink E1 Zoom 8 MP](https://reolink.com/us/product/e1-zoom/) is a separate
optical zoom comparison. Consider it only if the initial views lack detail at
the intended distance. The three-camera trial does not require it.

Revisit the Tapo C260 for a higher-rate fixed-framing comparison. Reconsider Eufy S350 once both local feeds are verified. Keep UniFi and Axis as [installation alternatives](hardware.md#alternatives). No medical or safety use.

[Project overview](../README.md)
