# Paired turn diagnostics

Configure the [paired bridge](PAIRED.md) privately. Include `diagnostics.py` with the bridge files. No firmware, HA automation, permission or adapter changes are required. All four settings below are optional. Keep the default of no transcript unless approved by the operator. Tell people in earshot when transcription is enabled. The satellite mute switch suspends new microphone input.

```json
{
  "defer_playback": true,
  "recover_context": true,
  "transcript_dir": "/absolute/owner-only/path/outside-git",
  "retry_transcription": true
}
```

* **Playback** waits for actual PCM or a failure cue before returning a one-use reference. Measure `first_write - reply_ready` to isolate bridge delivery and `first_write - input_end` to include the work of the model and tools. Neither shows when a speaker became audible. A stalled request has a deadline. A connection loss can happen after a command has taken effect. Verify state before repeating it.
* **Recovery** and **transcript storage** each opt into asynchronous OpenAI input transcription with `gpt-transcribe` for the same committed audio. Input text is an estimate and can differ from the voice model's interpretation. Input event IDs allow late arrival, including after the reply. Output comes from the model's audio transcript events. An interrupted response may have only a partial transcript.
* **Recovery** keeps up to five earlier paired turns in memory across a fresh connection during the configured idle interval. Only bounded text about the exchange, its outcome and public music search terms or titles is sent as historical background. No service requests are replayed. Recheck live facts. A write may be uncertain. Earlier text never authorizes an action. After idle expiry or process restart, the bridge makes no attempt to read old transcripts into the session. This is a shared device and the speaker may change.
* **Storage** uses an absolute path outside repositories, sync folders and shared storage. Its parent must exist. The final folder must have mode 0700 and belong to the bridge user. Files are owner-only JSON with one record per paired turn. The journal removes records older than 24 hours on startup and at one-minute intervals while running. The reader filters expired records immediately. If stopping or rolling back for an extended period, remove private records as needed. Separate HA caches, backups, provider retention and terminal history are outside this expiry.
* **Retry** requires transcript storage. On a missing or empty transcript it can send the same in-memory utterance once to OpenAI's file transcription endpoint, using the same model and project. Transcription and retries can incur charges. No recording is stored by the journal. Normal successful ASR needs no additional upload. The retry never invokes an action. An unavailable provider can still leave a visible gap.

## Inspect a turn privately

Start with the [local case index and agent review instructions](REVIEW.md). Optional turn assessment checks addressed exchanges with a separate tool-free text model. It can find missed opportunities even when the speaker says nothing further. With native tools and storage enabled, a speaker can also mark a mistake. Both the finding and marker expire with the original record.

```sh
python3.12 apps/voice/diagnostics.py /absolute/owner-only/path/outside-git --last 6
python3.12 apps/voice/diagnostics.py /absolute/owner-only/path/outside-git --last 1 --json
```

Use the UTC start and random session and turn IDs to join the user text, model-generated speech, intermediate calls and final outcome. Times inside a record are milliseconds from the first stage of that turn. The normal timing log uses the end of input as zero. Check both the model arguments and the transformed adapter request. A catalog search includes its public web search, selection and verification when made. A cache hit skips those requests. The adapter result is the local service boundary. Individual HA internal operations and the speaker's actual acoustic output require separate evidence.

Only the private trace contains conversation text and tool data. Common credential fields and credential-shaped strings are masked. Spoken information and device data can be sensitive even after filtering. Protect this directory, avoid screen sharing, and never paste these records into issues or public logs. A failed save reports only an error class to the ordinary log. Stop diagnostics by removing the private options and restarting the bridge. To roll back the code, restore the saved matching launcher and release.

## Verification

Run `make test`, `make demo-voice` and `make replay-voice` from the repository root. Use offline doubles for a delayed lookup, a cancelled request, a second connection, out-of-order speech events, a failed disk write, cache hits, denied pairing, retries and expiry. With permission, commission with a synthetic voice and simulated effects. Then try a read-only follow-up and interrupt a slow lookup on the physical satellite. Verify one answer, no duplicate actions and explicit interrupted or incomplete status where appropriate. Keep the issue open until physical testing is complete.
