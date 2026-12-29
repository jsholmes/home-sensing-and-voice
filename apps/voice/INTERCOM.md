# Phone intercom

Use the **Intercom** sidebar panel in the Home Assistant Companion app. Select a room or **All rooms**, then **Two-way** or **Send only**. Tap the mic, wait for **Tap to send**, speak and tap again. An unsent recording stops at 15 seconds and needs confirmation. Choose audio accepts a short file supported by the phone. The selected device plays the caller's voice.

For **Two-way**, keep the phone panel open. No wake word is required. The installation determines how each ready room replies.

- **Hands-free** (`chime`) plays a spoken invitation and a rising tone. Start speaking after the tone. Anyone near the speaker can be heard. **All rooms** offers this window in every ready room.
- **Button** (`button`) asks someone to double-press the speaker's centre button within 14 seconds. Wait for the acknowledgement sound to finish and the rising tone to play before speaking. If the player stays busy the room skips the reply.

Begin speaking within four seconds. Each room can return one reply up to 12 seconds long. The caller can hang up, replay a response or tap to speak again. **Send only** never requests room audio. Closing or hiding the page discards local clips and requests cancellation. An announcement that reached a speaker may finish.

This is half-duplex. The phone sends a complete message. Single-room audio returns progressively. Several rooms can respond independently to a broadcast, with labelled playback in order after the windows close. Unavailable, busy and muted rooms are skipped. No outgoing retries, automatic volume changes, permanent open microphones or new Jarvis tools.

## Installation

Use a trusted LAN. The intercom follows the existing HA connection. Local HTTP does not encrypt the panel's requests. Use a trusted HTTPS connection for untrusted networks. No public endpoint or administrative access token is required.

Start with the paired setup in [NATIVE_ASSIST.md](NATIVE_ASSIST.md). Back up the integration directory, its private configuration and the current pipeline settings. Use this branch's complete `home_assistant/custom_components/jarvis_input` directory, including the JS file. For each device use the entity registry to verify the exact ESPHome satellite, button event, mute and player. Confirm the double-press gesture is available and the device is assigned the paired pipeline. Other voice satellites do not join without explicit commissioning. Additional entries only authorize intercom routing.

Place a private `intercom.json` in the existing `.jarvis_paired` folder with mode 0600. Replace the synthetic values with existing IDs. Access requires the selected active HA administrator with control over every listed satellite. The panel is shown only to administrators. No permissions are granted.

```json
{
  "enabled": true,
  "native_phone": true,
  "user_id": "existing-owner-id",
  "mode": "button",
  "rooms": {
    "study": {
      "name": "Study",
      "device": "verified-device-registry-id",
      "satellite": "assist_satellite.example",
      "player": "media_player.example",
      "button": "event.example_button_press",
      "mute": "switch.example_mute"
    }
  }
}
```

Choose `button` for local acceptance, `send` to disable microphone replies entirely, or `chime` only after obtaining approval to open a reply window after the message. Include a clear, short spoken notice as `intercom-button.pcm` or `intercom-chime.pcm` for the corresponding mode. Use 0.5–5 seconds of 16 kHz mono signed little-endian 16-bit PCM, with no file header. Example copy for button mode is “Double press the button to reply.” In chime mode use “Intercom. Reply after the tone.” The adapter adds the tone. Generate the cue locally, keep it out of source control, and verify it is audible before relying on it.

Run a configuration check, then restart Core when idle. Refresh the panel after an update. Optional local readiness reporting includes the number of commissioned and currently ready rooms and whether the phone adapter registered. The [Companion navigation URL](https://companion.home-assistant.io/docs/integrations/url-handler/) for an iOS shortcut is `homeassistant://navigate/intercom` with the intended server selected.

## Transport and boundaries

- Secure browser contexts can use the microphone directly. On local HTTP, an iOS Companion version advertising [native microphone streaming](https://github.com/home-assistant/iOS/pull/5942) can use the phone's [WebRTC handoff](https://github.com/home-assistant/frontend/pull/54660). The user starts recording. A hidden HA camera-platform entity handles signaling for exactly one audio track from the app to the panel. It has no video source and never uses another camera. No Camera Labs switch is required. Only the owner can open a signaling ticket. The panel checks the session ID returned by the native app. The ticket expires in 32 seconds. The app may require iOS microphone permission. Device and network restrictions may affect WebRTC. Keep the file option available.
- Spoken content travels in memory to Core after Send. The local ESPHome media proxy consumes a short-lived WAV from a random loopback path. The speaker's current volume and HA transport apply. The adapter does not save media files or use text-to-speech to imitate the caller. Speaker playback acknowledgement does not prove audibility.
- The stock [Assist satellite](https://www.home-assistant.io/integrations/assist_satellite/) runs an announcement or an STT-only question. In the latter case the adapter checks frame identity and the active device, pipeline, session, mute and invitation. It uses Core's local speech detection and returns an opaque receipt. Audio is excluded from the bridge, model and conversation archive. Capture refuses existing audio queues and configured pipeline debug recording. A call may temporarily make the paired input unavailable to overlapping requests.
- Only the originating user and call ID can poll the response. The panel stops local input when hidden. The server discards call buffers after hang-up or six seconds without contact. The device may briefly remain in its reply state while the local question ends. Native HA state history, device logs and selected source files remain subject to their existing settings.

## Verification and rollback

Run `make test` and `make demo-voice`. For browser checks, supply Playwright 1.58.0 with its matching Chromium and WebKit builds and run `node apps/voice/check_phone.cjs`. All URLs are intercepted and audio is generated locally. The test includes real peer connections with a simulated Companion bridge. In a temporary copy inside the target Home Assistant Core environment run `python check_assist_core.py` and `python check_intercom_core.py` from this directory. These run against empty registries. They do not contact the household. The intercom test exercises native signaling, the installed question and announcement methods, local FFmpeg and a synthetic return path. The adapter uses version-specific Core interfaces. Repeat these checks before upgrades.

For physical acceptance, get permission first. Check the visible mic indicator, denial and cancellation, the full message, the spoken invitation, the rising tone, an audible reply, silence and hang-up. In button mode check the double press and acknowledgement. In hands-free mode check that no press is required. Verify that **Send only** closes without listening. Confirm ordinary wake-word operation afterwards. Commission a second device before testing physical broadcast and partial delivery. Keep the issue open until acoustic verification.

To disable, set `enabled` to false in the private file and restart Core. To roll back completely, restore the saved component directory and configuration, validate, restart Core and check the original assistant and automations. If a disabled signaling entity remains in the registry, confirm that it is the intercom-only entry before removing it. Do not change camera permissions, other camera entities, application credentials or firmware.
