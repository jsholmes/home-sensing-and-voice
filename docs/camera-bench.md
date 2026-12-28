# Camera bench

Run from the repository root on macOS or Linux with Python 3.12 and Make.
Setup installs the hash-locked Python packages, including Pillow and PyAV.
After setup these targets use generated data and IPv4 loopback only.

```sh
make setup
make check-cameras
make demo-cameras
```

Open [the local monitor](http://127.0.0.1:8765/) in a current browser on the
same computer. Keep the terminal open. If the port is busy, use
`.venv/bin/python -m apps.sensing.cameras --port 0` and open the printed address.
Closing a tab hides the dashboard. **Pause** stops all decoders and clears
their previews. **Resume** starts new workers. **Ctrl-C** ends the session.

## Rehearse a failure

1. Check **Synthetic mode**, three devices and four views. The E331 uses a
   color chart and the C120 a resolution chart. The C246D pair shows a
   generated scene and a crop of it. The moving marker helps spot a freeze.
   All four run through a real MJPEG decoder at a target of 12 fps.
2. Enlarge a view to inspect first frame time, frame count and retries.
   Select **Test recovery** and interrupt the telephoto view alone. Its
   preview should clear to unknown while the other three continue.
3. Repeat with **both lenses**. One C246D device interruption affects two
   views. Each selected worker stops for 2.5 s. A pass requires a fresh
   preview from each replacement within 10 s. Pause cancels a running test.
4. Compare the last minute of signal history with the event log. **Export
   report** downloads a JSON snapshot including the latest drill. Review
   it privately. It contains session times and health metadata, no media,
   connection strings, account details or raw decoder errors.

`make check-cameras` uses a temporary port and a 35 s exercise deadline. It
checks both lenses together and then all four views. Expect one outage and
reconnect each for the E331 and C120, two each for wide and telephoto.
`make test` also exercises an in-memory H.264 RTSP/TCP peer on loopback,
including disconnect and recovery, plus rejection and process cleanup tests.

## Read the measurements

| Field | Meaning |
|---|---|
| Online | The local decoder is delivering frames. A missing or expired preview makes that tile unknown. Startup allows 8 s. A 2 s delivery gap stops the worker. |
| Receipt age | Milliseconds since the supervisor received the last decoded frame at the status sample. The JPEG preview has a separate 2 s expiry. |
| FPS and video kbps | Decoded frames and encoded video payload bits delivered per second over up to 5 s, excluding the first batch in the interval. Allow 0.5 s to warm up. Preview refresh is slower. |
| Decode p95 | Local 95th percentile in milliseconds over at most 600 decode calls in 5 s, including calls returning zero or several frames. |
| Preview | Milliseconds from the local demuxed packet becoming available through decoding, JPEG conversion and receipt by the supervisor. Excludes camera buffering, network transit and browser display. |
| PTS | Presentation timestamp progress on each stream. Missing timestamps are unknown. Repeated or backwards time or accumulated lag of 2 s flags a discontinuity and hides the preview until a fresh connection. Advancing timestamps cannot prove that the scene is current. |
| Outages | Per-view losses after coming online. Gap duration runs from the last frame to recovery or pause. Events record detection time. Pauses and initial connection failures do not count as losses. |
| Reconnects and retries | Successful recoveries and attempted relaunches respectively. Retry delay backs off from 0.5 to 8 s. First connection and manual resume are separate. |

Counters cover the session. The report retains the last 100 events and 256
transitions per view and flags truncation. Camera latency, source drops and
lens skew remain null. The bench has no synchronized capture clock. Measure
these separately with a timed target during the [physical trial](camera-trial.md).
Keep the host awake. No result establishes occupancy, identity or safety.

## Optional input after separate approval

**Stop here without explicit approval for live video.** Agree on an isolated
bench, participants, test window and stop procedure first. Verify disabled
microphones, recording, uploads, tracking and independent storage on every
device. The application cannot check or change those settings. Use a trusted
single-user host, a private browser window without sync or extensions and an
isolated network with egress limited to approved devices. RTSP here is
unencrypted. Never expose the dashboard through a tunnel or port forward.

After approval, check the camera's own local account and RTSP settings.
[Reolink documents standalone paths](https://support.reolink.com/articles/900000630706-Introduction-to-RTSP/).
[TP-Link documents the Camera Account and lens paths](https://www.tp-link.com/us/support/faq/2680/).
Use dedicated local credentials. A cloud login is unsuitable. Keep other
viewers closed when testing concurrent streams.

Create an owner-only regular JSON file (mode `0600`) in a private directory
outside every Git checkout. This inert example uses loopback and no secrets.
Use a subset to start with the E331 alone. For an approved test replace each
authority privately with its local account and literal private IPv4 address.

```json
{
  "e331": "rtsp://127.0.0.1:8551/Preview_01_main",
  "c120": "rtsp://127.0.0.1:8552/stream1",
  "wide": "rtsp://127.0.0.1:8553/stream1",
  "tele": "rtsp://127.0.0.1:8553/stream6"
}
```

The low alternatives are `/Preview_01_sub`, `/stream2` for C120 or wide,
and `/stream7` for telephoto. Both C246D paths must share a host and port.
Verify the images are distinct manually. The bench accepts H.264 over TCP,
requests video only and has no device controls. Each worker relays one
connection to the configured endpoint. A redirect header stops the worker.
Some firmware may reject the relay's loopback request authority or use
different paths, codecs or authentication. This remains untested on hardware.

Only the explicit combination `--live PRIVATE_JSON --allow-live-video` with
`.venv/bin/python -m apps.sensing.cameras` starts configured inputs. It is
incompatible with `--check`. Never put stream URLs on the command line.
Open the bearer link from the temporary owner-only file beside the config.
The terminal prints its filename. The page clears the fragment, so reopen
the original link after a reload. Keep that link private. Any holder on the
host can view frames and resume inputs. Synthetic drills are disabled.

## Troubleshooting and rollback

- **Unknown** means there is no usable current reading. Check the process,
  the event log and the correct session link. Never fill a gap with another
  lens. If the control channel fails, stop the server in the terminal.
- **Authentication failed** or **Redirect blocked** stops automatic retries.
  Stop the server, inspect the approved endpoint privately and restart to
  reread corrected configuration. Resume alone reuses the existing settings.
- **Repeated timeouts** warrant checking stream availability, CPU load,
  keyframe delay and competing viewers. Try one approved lower-rate stream
  at a time. Stop on unexpected traffic or storage.
- **Rollback** with Ctrl-C, close private tabs and confirm the workers have
  exited. Remove any leftover access file after abnormal termination. Delete
  private config and exports per the agreed retention plan. Restore any
  separately approved device settings. No service is installed. To remove
  the software, revert the feature merge and rebuild the virtual environment
  from the previous lock.

## Browser checks

Setup requires Node 20+ and a Chromium browser. Install test dependencies
once. Use `CHROMIUM_PATH` for an existing executable or install the matching
Chromium build with `apps/sensing/cameras/node_modules/.bin/playwright install chromium`.

```sh
npm ci --prefix apps/sensing/cameras --ignore-scripts --no-audit --no-fund
npm test --prefix apps/sensing/cameras
```

The check starts its own synthetic server, blocks off-origin page requests
and exercises desktop and mobile layouts. It requires no running demo.
