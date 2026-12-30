# Voice PE commissioning

For the opt-in phone-to-room intercom, see [Intercom](INTERCOM.md). It also works with short voice memos.

For the cloud voice experiment, follow [paired streaming](PAIRED.md), [authenticated tools](PAIRED_TOOLS.md) and the optional [Home Assistant control and observation guide](NATIVE_ASSIST.md). Keep a local fallback available.

For opt-in [verified room skills](ROOM_SKILLS.md), use the Learning tab in the private console.

For missed requests, inspect the [private local console](CONSOLE.md) and use the [review and regression workflow](REVIEW.md).
For a coding pass, start with [turning a finding into a tested release](REPAIRS.md).

This helper prepares the server side of a stock Voice Preview Edition trial on Home Assistant OS. It targets Supervisor-managed installations with the official Whisper and Piper apps. It does not require ESPHome Device Builder, custom firmware, USB passthrough or a separate Docker host. It has been tested against simulated responses, not a live installation.

## Operator workflow

Run from a trusted local computer in this directory. Use a verified HTTPS Home Assistant origin or a loopback port forwarded to Core over an existing trusted SSH route. The example assumes that a tunnel already exists. Check the target in the UI first. Do not publish a port or put tokens in arguments, logs, chat or Git. Use an administrator token via the hidden prompt or inject HA_TOKEN from a local secret manager. Revoke any temporary token afterward.

With uv installed, run the offline tests and a read-only inspection first.

```sh
uv run --python 3.12 --with websockets==16.0 python -m unittest -v
uv run commission.py http://127.0.0.1:18123 --name "Local English"
```

Confirm backup age, recovery key availability and restorability independently. The helper can only see backup metadata. Review existing Wyoming entries, app settings, and the entities exposed to Assist. A new pipeline shares Assist exposure. Leave satellites muted until it is safe to proceed.

To apply to that same installation, use the same origin and name.

```sh
uv run commission.py http://127.0.0.1:18123 --name "Local English" --apply --backup-verified
```

The helper checks Supervisor health, a 5 GB pilot disk margin and a full backup record. It installs missing core_whisper and core_piper, enables automatic startup and starts stopped instances. It accepts only matching Supervisor Wyoming discovery forms. It uses the discovered entities and their advertised English languages to create a separate assistant with the built-in conversation agent. It checks the result and preferred pipeline ID. It does not alter Assist exposure, assign satellites, trigger speech, operate lights or change the network.

## Live validation and recovery

- Model downloads may take time. If interrupted, review Apps and Devices & services before rerunning. Existing apps can have their startup state changed. A pipeline name conflict stops creation. The setup is incremental, with no automatic uninstall. Supervisor endpoints and discovery forms can vary by version. If an integration has a different name or source, inspect it in the UI instead of accepting an arbitrary discovery.
- Follow [stock onboarding](https://voice-pe.home-assistant.io/getting-started/) for one unit. Use Companion Bluetooth and trusted 2.4 GHz Wi-Fi, approve physical pairing, then finish the discovered ESPHome integration. Assign the actual area and the new assistant only on that satellite. Verify mute, time query, local timer and playback before adding another. Follow the [two-room plan](../../docs/voice.md).
- To undo, mute and disconnect the test satellite, restore its previous selection and remove only the newly created assistant. Restore prior startup settings. Remove new integrations and apps only after verifying no other pipeline depends on them. Keep the backup available.

See the [local voice guide](https://www.home-assistant.io/voice_control/voice_remote_local_assistant/) and [Wyoming integration](https://www.home-assistant.io/integrations/wyoming/).
