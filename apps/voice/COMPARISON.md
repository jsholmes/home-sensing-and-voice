# Comparing voice architectures

**Decision so far** — keep the buffered reference. No provider has won a measured trial. The three offline fixtures have invented timings, errors and costs. They exercise the scoring rules.

```sh
.venv/bin/python apps/voice/comparison.py --cases
.venv/bin/python apps/voice/comparison.py
```

Use the same questions, trial order, expected responses, room data, satellite, firmware, mic positions and cold/warm definitions for all three runs. Only the voice architecture should vary.

| Trace file | System being evaluated |
|---|---|
| native.jsonl | Native speech-to-speech |
| duplex.jsonl | Full-duplex voice front end with a reasoning backend |
| modular.jsonl | Speech recognition, language model and synthesis in series |

1. Follow the [physical protocol](BENCHMARK.md#physical-test-protocol). Write a v1 trace per system. Use the exact turn IDs and targets in the case list. The fixture sets the studio to 71 F, the gallery disconnected, the library stale and the loft missing. Never route the action prompt to a real device.
2. Judge each response against the printed answer key. Mark incorrect responses as failed with reason `wrong_answer`. Include all failed attempts and their costs. Record the first useful sound. Record cancellation and provider stop on one server clock and interruption and final sound on one microphone clock. A mid-response interruption requires a real stop test.
3. For blind listening, generate a fresh private directory with `comparison.py --new-sheet /outside/repo/ratings`. Give the rater only ratings.csv and the corresponding randomly named, level-matched clips. Keep key.csv separate. Rate naturalness from 1 (distracting) to 5 (natural), with 3 meaning understandable but noticeable artifacts. Leave missing clips blank. The coverage count exposes missing ratings. Keep recordings and ratings private.
4. Run `comparison.py --traces /outside/repo/traces --ratings /outside/repo/ratings` with the same interpreter. The report rejects mismatched turn plans, firmware, hardware and evidence types. File names identify the architecture. The operator verifies the actual spoken prompts and versions. Server-only traces belong in the benchmark report. No server interval substitutes for sound.
5. Report median, p95, sample size and misses. Treat this eight-case set as a screening pass. Repeat with matched noisy, quiet and interruption conditions before choosing. Eliminate unsafe or consistently incorrect systems first. Prioritize accurate replies and instrumented playback latency, then blind preference, then cost per successful task. Never rank production models on fixture scores.

## Evidence checks

Supply all three trace files in the listed case order. Reordering the same IDs is a mismatch. Keep failed attempts in place. A second response to the same request cannot be marked successful. For a duplicate with no more specific cause, use `failed` with reason `other`. A successful interruption requires an audible answer before the interruption and a halt at or after it, all on the same acoustic clock. Count missed interruptions even when a server cancellation completed. Correctness still needs a human check against the answer key. Naturalness ratings require matched physical traces. They cannot be attached to the default fixture results.

## Optional native paid trial

Only the single-case native adapter is present. There is no background runner. No provider credentials are needed by tests. A paid run sends the supplied audio and any requested synthetic facts to OpenAI and writes the response WAV into a private directory. It cannot verify that the audio was generated synthetically. Check that yourself and use the exact case prompt. There is no operator recording here. Keep private recordings out of this command.

Run `.venv/bin/python apps/voice/paid_trial.py --help` for flags. An approved operator supplies all of the following.

- A dedicated OPENAI_API_KEY in the process environment and explicit `--allow-paid-synthetic`.
- A case ID other than the physical interruption, a synthetic mono 24 kHz signed 16-bit WAV of 0.1 to 10 seconds and one private trial directory outside Git.
- An integer cap in US cents for the entire directory and today's UTC date after reviewing [model context, output limits and prices](https://developers.openai.com/api/docs/models/gpt-realtime-2.1/). Stop and revise the calculation if any ceiling or rate increases.

For the reviewed model, the runner reserves 1,229 cents per attempt before connecting. It assumes two responses, each with up to 128,000 input tokens at 32 microdollars each and 32,000 output tokens at 64 microdollars each. This deliberately overestimates normal turns. The reservation is never refunded, including on connection failure. The database serializes reservations and rejects changes to the original cap. Keep the same directory and ledger throughout a trial. A new directory or deleted database starts a separate budget. This is a local admission limit. Provider price changes, other clients, taxes and unrelated usage are outside it.

For a completed native trial, `server_ms` contains relative [stage timings](STREAMING.md#finding-the-slow-stage-on-the-stock-path). Zero is the instant the synthetic input is ready, immediately before session setup. The first delta can be a discarded tool preamble. Inspect `after_lookup_delta` when a lookup occurs and `validated` for completion. No acoustic times are generated.

The result distinguishes response completion, estimated upper usage cost and reserved spend. Reconcile with provider usage before reporting actual prices. Keep failed reservations and mark missing cost data unknown. The adapter cannot establish first audible response, real interruption or a full comparison by itself. The duplex and modular adapters and consented measurements remain open.
