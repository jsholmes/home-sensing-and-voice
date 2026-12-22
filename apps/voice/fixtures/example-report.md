# Voice benchmark report

**SYNTHETIC. Invented numbers that exercise the report. Not a measurement of any device.**

Versions: satellite `demo-satellite`, firmware `0.0.0-demo`, bridge `demo`, provider `demo`, model `demo-model`

Clocks: `mic` (acoustic, ±10 ms), `bridge` (server, ±1 ms)

## Latency at the speaker

| Interval | Start | Target ms | Attempts | Measured | Failed | Unmeasured | Median ms | p95 ms | Within target |
|---|---|---|---|---|---|---|---|---|---|
| Wake phrase to audible cue | cold | 150 | 5 | 5 | 0 | 0 | 116.0 | 130.0 | 5/5 |
| Wake phrase to audible cue | warm | 150 | 34 | 33 | 1 | 0 | 120.0 | 143.0 | 33/34 |
| Speech to first audible answer | cold | 500 | 5 | 4 | 1 | 0 | 1110.0 | 1390.0 | 0/5 |
| Speech to first audible answer | warm | 500 | 26 | 21 | 4 | 1 | 495.0 | 700.0 | 11/26 |
| Speech to confirmed action | warm | 300 | 4 | 3 | 1 | 0 | 280.0 | 340.0 | 2/4 |
| Live-data question to useful answer | warm | 800 | 4 | 3 | 1 | 0 | 760.0 | 880.0 | 2/4 |
| Interruption to halted output | warm | 150 | 4 | 4 | 0 | 0 | 142.5 | 310.0 | 3/4 |
| Follow-up to first answer | warm | 400 | 4 | 3 | 1 | 0 | 395.0 | 410.0 | 2/4 |

Not exercised: speech to confirmed action (cold); live-data question to useful answer (cold); interruption to halted output (cold); follow-up to first answer (cold).

Median and p95 cover measured attempts only. Within target divides by every attempt, so failed and unmeasured attempts count against it. With fewer than 20 measured attempts, p95 is the slowest one.

## Reliability

| Measure | Result | Goal |
|---|---|---|
| Successful turns, cold | 4/5 (80.00%, 95% CI 37.6 to 96.4) | ≥ 99% |
| Successful turns, warm | 31/38 (81.58%, 95% CI 66.6 to 90.8) | ≥ 99% |
| Wakes recognized | 38/39 (97.44%, 95% CI 86.8 to 99.5) | ≥ 95% |
| False wakes | 1 in 12 h (2.0 per device-day) | < 1 per device-day |
| Silent failures | 4/43 | 0 |
| Turns with more than one reply | 1/43 | 0 |

## Failed turns

By reason: busy 1, incomplete 1, no_outcome 1, no_playback 1, provider_error 1, timeout 1, wake_missed 1, wrong_answer 1

| Turn | Start | Reason | Audible response | Observed |
|---|---|---|---|---|
| t05 | cold | timeout | no | wake phrase to audible cue 130.0 ms |
| t27 | warm | incomplete | yes | wake phrase to audible cue 134.0 ms |
| t28 | warm | no_outcome | no | wake phrase to audible cue 141.0 ms |
| t29 | warm | wake_missed | no | — |
| t30 | warm | no_playback | no | wake phrase to audible cue 105.0 ms |
| t35 | warm | wrong_answer | yes | wake phrase to audible cue 140.0 ms; live-data question to useful answer 720.0 ms |
| t39 | warm | busy | no | wake phrase to audible cue 118.0 ms |
| t43 | warm | provider_error | yes | interruption to halted output 310.0 ms |

## Server timing

Diagnostic only. API completion and delivered bytes do not prove playback. Times cover successful turns.

| Interval | Start | Attempts | Failed | Observed | Median ms | p95 ms |
|---|---|---|---|---|---|---|
| Input end to provider first audio | cold | 5 | 1 | 4 | 666.0 | 834.0 |
| Input end to provider first audio | warm | 38 | 7 | 31 | 294.0 | 528.0 |
| Input end to provider done | cold | 5 | 1 | 4 | 888.0 | 1112.0 |
| Input end to provider done | warm | 38 | 7 | 31 | 392.0 | 704.0 |
| Input end to first chunk at the client | cold | 5 | 1 | 4 | 943.5 | 1181.0 |
| Input end to first chunk at the client | warm | 38 | 7 | 31 | 416.0 | 748.0 |

## Cost

| Basis | Turns priced | Total USD | Spent on failures | USD per successful turn |
|---|---|---|---|---|
| estimated | 42/43 | 0.410000 | 0.060000 | — |
