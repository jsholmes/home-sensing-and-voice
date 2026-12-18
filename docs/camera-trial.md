# Camera trial

**Proposed experiment · 2026-12-17.** Which camera gives a useful sleep and wake timeline when someone is still, moving in sleep or partly hidden? Establish the baseline on one unit before testing more. All results below remain to be measured.

## Candidates

One of each. Prices are US planning estimates. The first three were listed in stock at B&H at review time. Check the exact model and firmware again before purchase.

| Model | Advertised video | Role | USD |
|---|---|---|---:|
| [Reolink E331](https://www.bhphotovideo.com/c/product/1927505-REG/reolink_wcep5mp05pt_e_series_e331_2k_5mp.html) | 2880 × 1616, 20 fps | Baseline. Dual-band Wi-Fi, H.264, [local main and substreams](https://reolink.com/us/product/e331/) | 39.99 |
| [Tapo C246D](https://www.bhphotovideo.com/c/product/1922986-REG/tp_link_tapo_c246d_indoor_outdoor_dual.html) | Two 2304 × 1296 views, 15 fps | Fixed overview plus motorized telephoto. Test simultaneous local feeds | 69.99 |
| [Tapo C120](https://www.bhphotovideo.com/c/product/1792708-REG/tp_link_tapo_c120_indoor_outdoor_wi_fi.html) | 2560 × 1440, 20 fps | Fixed view. Compare [850 and 940 nm illumination](https://www.tp-link.com/us/home-networking/cloud-camera/tapo-c120/fb01/) | 34.99 |
| [Reolink E1 Zoom 8 MP](https://reolink.com/us/product/e1-zoom/) | 3840 × 2160, 20 fps | Test whether 3× optical zoom improves eye visibility at a distance. Verify 4K version | 109.99 |

B&H subset **$144.97**. Full trial **$254.96**. The E331 is a different model from the E1 Zoom. The latter adds optical zoom and a fourth viewpoint. Two lenses mounted together share most obstructions and a failure domain. Do not count them as stereo depth or independent evidence of identity.

## Acceptance checklist

- [ ] **Bench first.** Use a moving target and resolution chart. Record firmware, lens, codec, delivered frame rate, timestamps, bitrate, decode cost and local latency. Test startup, power cycle, Wi-Fi interruption and overnight recovery with WAN blocked after setup. Log gaps as unknown. Keep credentials outside Git and redact URLs in logs.
- [ ] **Check the C246D explicitly.** [TP-Link](https://www.tp-link.com/us/support/faq/2680/) documents wide RTSP paths `/stream1` and `/stream2`, telephoto `/stream6` and `/stream7` (high and low respectively). ONVIF exposes only the wide view. Open both high streams together, verify distinct images and check for dropped frames, skew and reconnects. If necessary try low wide plus high telephoto. Verify pan control separately before designing automated tracking.
- [ ] **Compare optics.** Start with fixed framing from nearby positions. Measure pixels across the same target, focus, exposure, motion blur, glare and usable detail in daylight and darkness. Test each IR emitter alone and then together. Disable white spotlights, sirens and tracking. Change distance and zoom separately. Follow [mounting precautions](hardware.md#camera-choice).
- [ ] **Replay the same intervals.** Use approved local samples with audio off by default. Include quiet wakefulness, twitches, rocking, contact naps, occlusion, empty space, transfers and outages. Use independent review labels with uncertain intervals marked. Keep raw data private. Compare 1, 2, 5, 10 and 15 fps, plus 20 where native. Use timestamps, skip unsupported rates and avoid upsampling. A [10 Hz laboratory study](https://www.mdpi.com/1424-8220/19/5/1075) motivates testing lower rates. It does not validate this setup.
- [ ] **Change one variable at a time.** Compare fixed versus tracking with camera movement flagged. Add a genuinely different angle, then test cross-room continuity separately. On synchronized intervals compare vision alone, vision plus ODS radar, vision plus C5 CSI and all three. Evaluate optional audio separately. Keep voice functional during sensing outages.
- [ ] **Report the decision.** For each condition report sample size, missed wakes, false wakes per hour, onset and wake timing error, unknown fraction, outage duration and compute load. Compare held-out days using the [roadmap](roadmap.md#evaluation). Select a default and document where a second angle or optical zoom pays off before replicating elsewhere.

## Deferred options

The Tapo C260 (4K, 25 fps), C560WS and C220 were unavailable at B&H at review time. Revisit the C260 for a higher-rate fixed-framing comparison. Reconsider Eufy S350 once both local feeds are verified. Keep UniFi and Axis as [installation alternatives](hardware.md#alternatives). No medical or safety use.

[Project overview](../README.md)
