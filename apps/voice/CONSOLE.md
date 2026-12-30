# Local conversation console

The console runs on the bridge host. It reads the [paired journal](DIAGNOSTICS.md), optional transcript database and filtered bridge logs. It has no audio input, intercom, device command, replay-to-house, model request or deployment endpoint. A review is a model-generated assessment of visible evidence. It can be wrong. Open the next turn and check the actual tool result before deciding to change anything.

## Private setup

Reviews separates open suggestions, deployed changes and missing assessments. The original verdict stays visible inside the conversation. A release marked **Awaiting a voice check** has an operator-recorded deployment and test count. **Verified in use** requires a separate confirmation. The [local repair log](REPAIRS.md) expires with its source trace. The console has no write path for these records.

1. Use Python 3.12 on macOS or Linux under the same unprivileged account as the bridge. Install the source under a private release directory, outside synchronized and shared folders. Include `turn_console.py`, `console_data.py`, `tailnet_console.py`, `console/`, `diagnostics.py`, `review_turns.py`, `feedback.py`, `room_skills.py` and `turn_storage.py` from the same revision. The runtime uses the standard library and `lsof` from `/usr/sbin` or `/usr/bin`.
2. Configure any approved [split retention](DIAGNOSTICS.md#optional-split-retention) on the paired bridge first. The console cannot turn on recording. Give the console a separate mode 0600 JSON file with display settings and locations. Exclude device identifiers, provider keys, TLS files, login details and household policy. Set these values from the active deployment. Omit `transcript_archive` if disabled. Set `started_at` to the true ISO recording start if known.
3. Set `release` to the absolute private bridge release directory, named `release-` followed by 8 to 40 lowercase hexadecimal characters. It and its parent must be owner-only. The console reads `bridge.log` in matching sibling releases. The status check looks for an owned listener at the configured bridge endpoint writing to the active log. Use literal addresses as displayed by `lsof -nP`. This checks only the local bridge.
4. Start the console from the chosen release. Keep this process running while using the site.

```json
{
  "title": "Test room",
  "bridge": "Example Mac",
  "bind": "127.0.0.1",
  "port": 9998,
  "release": "/private/example/releases/release-00000000",
  "transcript_dir": "/private/example/traces",
  "transcript_archive": "/private/example/text",
  "trace_hours": 48,
  "record_audio": true,
  "timezone": "UTC",
  "model": "example-voice",
  "asr": "example-asr",
  "assessment_model": "example-review"
}
```

```sh
umask 077
python3.12 -B turn_console.py --config "$PRIVATE_CONSOLE_CONFIG" --port 18734
```

Open `http://127.0.0.1:18734/` on the same machine. The address, host, origin, API header, peer socket owner and forwarded headers are checked. A browser helper running as a different user or a missing socket owner lookup will be denied. Keep the direct loopback port off reverse proxies and public sharing. The trust boundary includes every process running under this account. Protect the login session, browser profile and disk. Use a private window when helpful. Responses disable caching. A saved WAV, screenshots, browser history, system backups and copies outside the service are separate.

On Linux the listener and log checks need visibility of the bridge process under the same UID. Verify that the active process owns the listening socket and has its release log open as stdout or stderr. If either check fails, the display may show offline. Keep the console on loopback. A browser on a different machine needs an authenticated route.

## Optional private devices

With separate operator approval, add a `tailnet` object in the owner-only console configuration. Set `host` to the server’s exact MagicDNS name under `.ts.net` and `owner` to its exact Tailscale login. Keep these values private. Use an existing, signed-in, personal and untagged machine with HTTPS enabled. The console does not enable HTTPS, edit access policies, request a certificate manually, clear Serve configuration or start Funnel.

The optional route uses [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve#identity-headers) on a separate HTTPS port 9443. The console starts Serve in the foreground for its own lifetime, on a fresh loopback backend with an internal routing prefix. The browser visits the HTTPS hostname and port with no secret in its URL. Each request must carry a matching host, HTTPS context, one Serve identity and an address assigned to an untagged device owned by that user. Route checks and membership refresh on demand with a 45-second cache. The local socket owner check is separate and rejects proxy headers. Treat trusted local processes, including programs with access to the local Tailscale client and routing configuration, as part of the trust boundary.

Check the chosen port is available and compare Serve status before and after commissioning. Do not copy proxy details into tickets or logs. Verify the owner can connect, unrelated users cannot, the new port has no Funnel setting, and pre-existing routes are unchanged. If Serve is unavailable at startup, the local view remains usable. Restore connectivity and relaunch the console. Stop the console normally and confirm its transient route disappears before decommissioning.

### Linux with a separate Serve service

Use this option for a root-owned Tailscale daemon and an unprivileged console. The direct loopback console can run in parallel using a separate configuration without the `tailnet` field. Keep the HTTPS configuration private and include the pinned owner and host as above. Use a distinct owner-only runtime directory that is cleaned when the service stops. A private socket is created there. Never replace a socket belonging to a running instance.

Run under the bridge account with the following command.

```sh
python3 -B socket_console.py --config "$OWNER_VIEW" --socket "$RUNTIME/view.sock"
```

In a separate supervised process run `tailscale serve --https=9443 "unix:$RUNTIME/view.sock"` with the necessary system privileges. This is a foreground route. The console checks the Linux peer UID, the exact foreground proxy target, HTTPS, the owner and the requesting device. A missing route, an identity mismatch or a public route fails closed. The bridge account needs only read access to Tailscale status. Check access from an approved device and rejection of a direct unprivileged socket client. To roll back, stop the forwarding process first, then the private view. Leave unrelated routes untouched.

## Optional comments

Set `feedback_dir` to an absolute, owner-only directory outside the repository in the private console profile. Pre-create it with mode 0700 when the rest of the service filesystem is read-only. Grant writes only to this directory. The optional `feedback.sqlite3` database has mode 0600. Without this setting all POST requests remain disabled. The only write API is `POST /api/turn/<id>/comments`. It requires the same owner checks as the journal, a matching browser Origin, same-origin Fetch Metadata, the console header and bounded JSON. For a second read-only route omit this setting there.

Open a finished turn and choose **Comment**, including on an incomplete transcript or a text-only archive entry. Write the desired behavior and choose **Queue for review** or press Command/Ctrl + Enter. A draft stays in the tab and follows its turn. The same submission can be retried after a network interruption. Use up to 2,000 characters per comment and 64 comments per turn. Keep credentials and sensitive configuration out of comments.

**Reviews → Your comments** links each entry back to the exchange. An open comment appears in the private [coding backlog](REVIEW.md#comments-in-the-coding-queue). Resolve it to remove it from that queue, reopen it for further work, or delete it. The text stays until deleted. A comment never extends the recording or trace lifetime, changes the original assessment, invokes a model, or grants permission to act. Backups have separate lifetimes.

## Inspect an exchange

* **Conversations** opens the latest available speech or recording. Use `/` to search and arrow keys to move through results. Use the previous and next buttons to step through one session. An incomplete input can have a reply and recording. Older entries may have no audio. Playback is local to the browser. Saving a copy extends its lifetime beyond server expiry.
* **Tool calls** expand into proposal and execution layers. Compare arguments, returned status and timing. Layers can describe the same operation. A successful service return does not establish a physical effect.
* **Timing** shows overlapping spans, measured from turn start. The first-audio metric stops at the first output write. The event list and raw record preserve observed fields. Common credential-shaped fields are masked. The console does not expose private model reasoning.
* **Learning** shows [verified room skills](ROOM_SKILLS.md), recent outcomes, room relationships and measured repeat performance. The owner view can pause, resume and forget skills or relationships.
* **Reviews** separates proposals, other outcomes and coverage gaps. A new assessment records its current evidence and an earlier turn reference if used. It has no tools and proposes synthetic tests only. Follow the [review workflow](REVIEW.md) before any changes.
* **Logs** groups records by release. Older timing lines use the end of speech as zero and some have no wall time. Matches by sequence, outcome and latency are tentative. Only projected timing fields and recognized service events are shown. Stack frames, unknown text and unsafe files are excluded and counted. Rotate logs over 8 MiB separately. Timing logs have a separate lifetime and may outlive a turn.
* **System** shows the active configuration and retention policy. Recreate the display configuration when switching the paired release. Refresh the page if the app was asleep.

## Verify and roll back

Run `make test`, `make demo-voice` and `make replay-voice`. For the browser check on macOS, use Playwright with its matching Chromium or specify `CONSOLE_CHROMIUM` for a local executable. The fixture creates an isolated loopback service with synthesized tones. It exits with the test. Set `CONSOLE_SHOTS` to an existing private scratch directory for synthetic screenshots.

```sh
PYTHON="$PWD/.venv/bin/python" node apps/voice/check_console.cjs
```

On the installed instance check the expected local owner, read-only journal routes, optional comment controls, rejection of non-owner and cross-origin requests, expiry and a recent turn. Validate a new recording only with an authorized speaker. Stop the console process to remove browser access. To stop new capture or change journal lifetime, follow the bridge rollback in [diagnostics](DIAGNOSTICS.md). Keep the audio-capable cleanup in place through the last expiry or arrange authorized removal. Avoid altering the permanent text archive during a rollback.
