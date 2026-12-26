# Paired follow-ups and home tools

This guide describes the two-tool baseline. The separate [household extension](NATIVE_ASSIST.md) adds on-demand queries, verified controls, native countdowns, lists and local review. Its new capabilities require separate opt-in. Keep the baseline disabled on an untrusted network.

This opt-in extension to [paired streaming](PAIRED.md) needs a working single-satellite setup, a trusted LAN and an operator who has approved the device, cloud usage, rooms and allowed actions. Keep all site data and certificates outside source control. Run the baseline without the private policy or bridge options to leave these capabilities disabled.

## What changes

- The paired input opens a connection only after a local wake or a bounded follow-up. It upgrades to mutual TLS 1.3 before sending the identifiers, microphone audio or tool traffic. A client with an untrusted certificate cannot initiate a tool turn. There is no fallback to plaintext input in this mode. The existing Wyoming conversation references and reply audio still use a private plaintext LAN connection. Avoid sensitive content.
- By default the bridge can ask the stock satellite to continue for up to two additional turns. On each follow-up the adapter waits up to four seconds for Core's local speech-start event, retaining roughly half a second of lead-in. Silence returns an empty STT result locally. The reference firmware ignores the no-text error. Music startup suppresses the next capture to limit self-triggering. Nearby conversation can still trigger a follow-up. Use the hardware mute switch to suspend listening.
- The adapter checks the existing Assist run, service and frame provenance. A receipt ties a short-lived tool connection to that turn. Only after a valid conversation claim can the model request a lookup or playback. The bridge accepts one home topic per turn, up to two tool rounds and one playback operation. It never supplies arbitrary HA services, entity IDs, audio URLs, credentials or command lines to the model.
- A lighting question reads current Lutron states. House-wide results include totals and counts by active or unknown area. A single requested room can include control names. Unknown is separate from off. Counts are of controls, which may include groups, dimmers or outlets. No switch commands are available.
- Music status and transport use selected Sonos entities. An unqualified play request resumes an existing source or starts an operator-defined station. Without either, the assistant asks for a selection. A named catalog request can insert and play a Spotify link via Sonos while preserving its queue. The search uses a separate paid, domain-limited request, checks for a matching source and verifies public Spotify metadata. It can select a different recording than intended. Spotify must already be configured on the Sonos system. See [Sonos media playback](https://www.home-assistant.io/integrations/sonos/), [public item metadata](https://developer.spotify.com/documentation/embeds/reference/oembed) and [domain filtering](https://developers.openai.com/api/docs/guides/tools-web-search). No Spotify account or personal playlists are acquired by this adapter.
- A playback request affects one selected, ungrouped player. Start, resume and skip require unmuted volume above zero and at most 50%. Pause and stop are still available on the selected standalone player. No grouping, unmuting or volume adjustment occurs. A service acknowledgment alone is reported as sent. The adapter checks the resulting player state, never retries an uncertain effect, and cannot prove audibility. Once dispatched, an interruption cannot take an action back.
- The device check cannot authenticate a speaker. Anyone audible to it can use the enabled capabilities. Do not add privileged operations to this path. Tool outputs can remain in the short model conversation. Catalog lookups send search terms to the search provider and public item identifiers to Spotify. Up to 64 successful selections are cached in process memory. Timing logs use fixed labels without queries, audio, names or raw provider responses.

## Private setup

1. Confirm the fallback and save the previous launcher, assistant, integration directory and settings fingerprints. Record the actual pipeline and addresses using the paired guide. Have an operator approve the proposed capability list.
2. Use two private directories with owner-only access. On the bridge keep `bridge.key`, `bridge.pem` and the public `adapter.pem`. On the HA side use `/config/.jarvis_paired/` with `adapter.key`, `adapter.pem`, the public `bridge.pem` and `policy.json`. Generate each key locally and exchange only public certificates over a trusted channel. Use a dedicated, non-CA leaf per endpoint. The server needs the DNS subject alternative name `voice-bridge.local`, which is checked independently of the LAN address. Match server and client extended key usage, verify fingerprints and record rotation dates. Never share a private key. In a fresh private directory an example server certificate can be created with OpenSSL 3 or later.

```sh
umask 077
openssl req -x509 -nodes -days 365 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
  -subj /CN=voice-bridge.local -addext subjectAltName=DNS:voice-bridge.local \
  -addext basicConstraints=critical,CA:FALSE -addext extendedKeyUsage=serverAuth \
  -keyout bridge.key -out bridge.pem
```

For the client certificate, use the same recipe on the adapter host with `voice-adapter.local`, `clientAuth`, `adapter.key` and `adapter.pem`.

3. Add `"paired_tls": "/private/example"` to the existing external bridge configuration. Opt into `"followups": true` or `"playback": true` individually on both endpoints. A separate `"catalog_model": "gpt-5.4-mini"` setting on the bridge enables public music lookup with its existing provider key. Omit it to avoid this cost. Start with the synthetic policy shape below and replace each value privately. A missing or mismatched pairing fails closed. The input directory must contain a complete policy if present.

```json
{
  "host": "192.0.2.10",
  "port": 12000,
  "device_id": "example-device-id",
  "satellite_id": "assist_satellite.example",
  "room": "Fixture A",
  "followups": true,
  "lights": true,
  "playback": false,
  "players": {"media_player.fixture_a": "Fixture A"},
  "stations": {"Fixture radio": "https://example.org/audio"},
  "sonos_radio_stations": ["Fixture radio"],
  "fallback": "Fixture radio"
}
```

4. Use matching source revisions on both sides. Verify the paired gate against the installed Core before replacing any files. This version depends on the Assist run registry, device audio capture, per-run debug events, native continuation flag and the installed Lutron and Sonos state formats. Test the configuration before an authorized reload. Start only the selected bridge. Check the previous default, local fallback, exposed entities, automations and the single satellite afterward.

## Station playback and follow-ups

Some Sonos players reject an extensionless stream with UPnP error 714. For public radio stations only, list their exact configured names under `sonos_radio_stations`. The adapter validates the original HTTPS addresses and uses the [SoCo radio URI format](https://soco.readthedocs.io/en/latest/api/soco.core.html#soco.core.SoCo.play_uri) for these names. Sonos handles the stream connection. Do not rely on the radio transport to guarantee HTTPS. Keep credentials, private endpoints and tokenized URLs out of the list. All other links keep their original format. Remove the list to undo the conversion.

Playback is requested once. When starting a stream the adapter checks for playback for up to 3.5 seconds including dispatch. It returns as soon as the requested change is observed. Error 714 reports an unsupported format. Other service errors can leave playback unconfirmed. A quiet, standalone target allows the usual follow-up after a rejection or an unconfirmed start. Active playback, buffering, a pending request or an unknown player blocks that capture. The adapter checks again at the start of the next turn and when speech is detected so a late music start can still prevent upload.

Run `make test` and use `check_assist_core.py` in a temporary copy on the target Core build. It simulates rejection, a follow-up, delayed playback and a successful start without contacting any speaker. For an authorized physical check, use an idle standalone player with a known volume and empty source. Confirm the resulting state and restoration. Restore the previous component and private policy together to roll back, check the configuration and restart Core when idle.

## Optional voice and continuing conversation

Select a built-in [Realtime voice](https://developers.openai.com/api/docs/guides/realtime-conversations) in the bridge configuration. For British English, try `"voice": "ballad"` with `"voice_style": "british"`. The defaults are `marin` and `default`. The style steers delivery, but the underlying voice has a strong accent of its own. Listen to several consecutive replies including a short answer, a number and a tool result. Pitch, transcripts and the assistant's own description cannot establish the accent.

The optional bridge setting `"voice_rate": 0.93` lowers the pitch by about 1.26 semitones and makes speech 7% slower. Playback converts each chunk as it arrives, retaining the 24 kHz output format. The default `1.0` passes the original speech through unchanged. Values outside 0.9 to 1.1 are rejected. The rate applies to replies only.

To raise quiet speech independently of the device volume, set a maximum gain such as `"voice_gain_db": 6` in the private bridge configuration. The range is 0 to 18 dB. The default of 0 bypasses leveling. Positive settings limit peaks and sustained loud sounds, so actual gain varies. The bridge applies this to each answer after rate conversion. It uses 5 ms of lookahead and holds less than 10 ms of audio across chunks. Error cues, other media, microphone input and intercom audio bypass this stage.

Compare several short and long replies with a familiar prompt at the same speaker volume. Check quiet speech, loud syllables, the end of the last word and interruptions. Run `.venv/bin/python -m unittest discover -s apps/voice -p test_voice_level.py` for synthetic clipping and streaming checks. To undo leveling, remove `voice_gain_db` or set it to zero and restart only the idle bridge.

Restart the idle bridge to apply voice settings. When changing voices, refresh the dedicated Wyoming entry and match the named voice in the assistant editor. The bridge generates the audio during conversation processing, before the TTS request arrives.

To renew the local window after every eligible answer, set `"followups": true` and `"rolling_followups": true` on **both** private configurations and `"defer_playback": true` on the bridge. Renew only with consent from the operator. Update the adapter and reload Core. An older peer retains the two-follow-up limit. To undo just this feature, disable `rolling_followups` on the bridge and restart it while idle.

- The first local wake uses the ordinary path. On a negotiated continuation the adapter sends speech to the provider after local detection. A separate text-only decision on the same session costs an extra model pass before any tools or answer. A direct new question, relevant fragment or answer can continue. A dismissal, conversation directed elsewhere, timeout or invalid decision ends quietly. Classification can make mistakes and cannot identify speakers.
- The initial receipt cannot rearm a rolling conversation. Just before releasing the first audio, the bridge asks once over the authenticated channel using the original turn reference. Only the current adapter can acknowledge. Depth two covers all later continuations. An acknowledgment never grants extra tool calls. Music suppression still applies. The last of 30 admitted turns per rolling hour in this process cannot rearm. Rejected speech counts toward the budget and closes its session. Local silence uses no provider turn.
- Optional [private diagnostics](DIAGNOSTICS.md) may include overheard speech even when the outcome is `ignored_followup`. The classifier verdict stays out of assistant speech. Neither ignored nor undecided speech enters restored history. Measure the decision using `gate_start` and `gate_keep` or `gate_stop`.
- Check four or more consecutive replies, then silence. Confirm a new wake is necessary. Try a harmless remark to another person and check that no answer or action followed. Validate playback suppression with a simulated player. In a separate Core environment run `check_assist_core.py` for the adapter and local silence tests.

## Optional local speech check

A room sound can trip the adapter's speech-start event. On a paired rolling follow-up the optional [speech check](FOLLOWUP_SPEECH.md) holds the original stream until there is speech evidence. Rejected windows finish without an upload, recording or clarification. Every accepted window still goes through the conversation relevance check. Wake requests take their existing path.

## Verify and recover

Run `make setup`, `make test`, `make demo-voice` and `make replay-voice` at the root. The loopback TLS tests require the OpenSSL command. The suite uses disposable test certificates, mock players, synthetic PCM and a fake model. No household account or cloud call is required.

Start physical testing with a light count and follow up by changing rooms. Verify the answer against the control list and verify that silence produces no extra provider turn. Check that a clock question triggers no other lookups. Confirm the intended target and volume before an authorized play and pause test. Inspect timing marks for `followup`, `lights_ok`, `music_info_ok`, `catalog_miss`, `transport_sent`, `transport_ok` or `transport_unconfirmed`. Record the first audible words separately.

For rollback, select the previously verified fallback. Stop only this pilot's idle listener. Restore the exact previous adapter, move the optional private policy directory out of the active path, and restore the matching previous launcher and configuration. Check Core and restart it in the approved window. Verify both assistants before returning the satellite to service. Never restore global files from an old snapshot.
