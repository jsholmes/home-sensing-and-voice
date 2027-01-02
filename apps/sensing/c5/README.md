# Wi-Fi lab with independent C5 links

Working thread [#152](https://github.com/jsholmes/home-sensing-and-voice/issues/152) under #86. This is a **5 GHz bench experiment** separate from the synthetic 2.4 GHz exercise in #101. No changes to shared contracts, cameras, voice, presence or alerts. Check the issue for hardware verification and unresolved items. Keep public updates aggregate and generic.

## Signal path

An ESP32-C5 DevKitC-1 with 8 MB flash joins a private WPA2/3 personal network, uses 802.11a station mode and forwards batches over TLS after a 90 ms delay per request. Access point responses provide traffic for sensing. The callback filters for the associated AP without enabling promiscuous mode. No Wi-Fi payload is sent as telemetry. The callback accepts only the 106-byte legacy training format. The decoder discards the first complex pair and trailing two bytes, then reads 25 signed 12-bit little-endian I/Q pairs. See [Espressif's format notes](https://github.com/espressif/esp-idf/issues/18118). Check this again on SDK or hardware changes. Other packet formats yield no samples. UART mirrors CSI for private bench diagnostics at 115200 baud.

The receiver compares each of three recent normalized subcarrier amplitude vectors with its nearest earlier match in a 12-sample window, takes the median distance and learns a heuristic threshold from 90 initial scores. The display requires three high scores within 850 ms. Batch timestamps are reconstructed relative to receipt using device ticks, so delivery jitter affects timing. An empty report can show that a node is connected while the measurement is unavailable. Sequence gaps and reboots reset calibration. History is limited to 300 samples, with at most 30 seconds exposed. No sample files or access logs. Reloading clears browser-only trial summaries.

**Limits.** One link cannot identify the person, localize motion to a room or establish occupancy. Wi-Fi traffic, reflections, interference and other people can all affect the score. Use quiet controls, flag other movement, repeat trials and watch for sample loss. Compare the USB bench with wireless transport before drawing conclusions. Moving the board or changing the AP calls for a new baseline. A power cycle restarts calibration.

## Offline checks

From the repository root, run `make setup`, `make test`, `make demo-voice`, `make demo-zones` and the following focused tests. No hardware or private service is needed.

```sh
.venv/bin/python -m unittest apps.sensing.c5.test_receiver
npm ci --prefix apps/sensing/cameras --ignore-scripts --no-audit --no-fund
node apps/sensing/c5/browser.cjs
```

## Private setup

Use explicit authorization for each device and destination. Keep credentials, network addresses, CA materials, factory backups and all build products outside Git. Use a mode 0700 local directory and umask 077. The signing key stays offline from the receiver. Back up its private copy securely. A lost signing key requires physical access.

1. Install [ESP-IDF v5.5.3](https://github.com/espressif/esp-idf/releases/tag/v5.5.3) with ESP32-C5 tools. Use the IDF shell. Save and verify a full device backup with esptool before changing layout. Check flash capacity and security state. Never flash over an unknown or protected layout.
2. Generate a dedicated application key with `espsecure.py generate_signing_key --version 2 "$PRIVATE/sign.pem"`. Generate a unique token of 32 random bytes encoded as 64 lowercase hex digits in `token`. Issue a TLS server certificate for DNS name `receiver.internal` from a dedicated private CA. The public trust anchor goes into `anchor.pem`. Use the matching server cert `receiver.internal.pem` and private key `tls.key` only on the receiver. Keep the CA private key separate. The board verifies the CA and name. This profile has no trusted wall clock to check certificate expiry.
3. Run the following from this directory, substituting absolute environment values. Use a new empty private build directory per release. Numeric versions increase monotonically.

```sh
umask 077
out="$PRIVATE/build-$VERSION"
mkdir -m 700 "$out"
cp firmware/sdkconfig.defaults "$out/defaults"
printf 'CONFIG_SECURE_BOOT_SIGNING_KEY="%s/sign.pem"\n' "$PRIVATE" >> "$out/defaults"
idf.py -C firmware -B "$out/build" -DIDF_TARGET=esp32c5 -DSDKCONFIG="$out/sdkconfig" \
  -DSDKCONFIG_DEFAULTS="$out/defaults" -DPROJECT_VER="$VERSION" build
espsecure.py verify_signature --version 2 --keyfile "$PRIVATE/sign.pem" "$out/build/c5_radio.bin"
python provision.py "$PRIVATE" "$RECEIVER_LAN_IPV4"
```

Run provision.py only for initial provisioning or credential rotation. It reads the Wi-Fi name and passphrase without echo and creates an exclusive identity.bin. This file and the device flash contain secrets in plaintext. Remove the temporary image after verification. This pilot uses [signed app verification without hardware secure boot](https://docs.espressif.com/projects/esp-idf/en/v5.5.3/esp32c5/security/secure-boot-v2.html). No fuse changes or physical tamper protection.

4. Use the generated flash_args for the initial USB write. Check offsets against partitions.csv. Add the identity at 0x12000. On this C5 layout the other images are bootloader at 0x2000, table at 0x8000, initial OTA data at 0x10000 and signed application at 0x20000. Verify hashes. Confirm association, fresh samples, threshold and report sequence before switching to a USB power supply. Keep UART available for recovery.
5. For subsequent updates, place only the signed application in the private receiver configuration directory as `N.bin` with an incremented release number N. Verify the SHA-256 after transfer. Provision a stable authenticated transfer window. The server permits 90 seconds for writing the application. Publish by atomically replacing the `release` file with a file containing N. Stop offering it by removing the marker. Confirm a slot change, increasing sequence, pending clearing and fresh data. The pending app must deliver 15 consecutive sample-bearing reports within 90 seconds. Test failures with offline doubles first. If the previous app returns, withdraw the marker before troubleshooting. Use a higher release number for a fix. For USB recovery restore the verified full original image for that exact device. Do not overwrite signing material.

## Receiver

Use a dedicated unprivileged system user and the provided systemd unit on a private Linux guest with Python 3.12+. Install receiver.py, score.py and watch.html as root-owned read-only files in /opt/c5-radio. Set /etc/c5-radio to root:c5radio 0750 with node.json, token, receiver.internal.pem and tls.key at 0640. Only the operator stages releases. Reserve a stable receiver address. The address lists below are illustrative.

```json
{
  "lan": "192.0.2.10",
  "sources": ["192.0.2.20"],
  "viewers": {"198.51.100.10": ["198.51.100.20"], "127.0.0.1": ["127.0.0.1"]}
}
```

Allow TCP 8843 only for the intended private device network and TCP 50271 only over loopback and a trusted encrypted VPN for explicitly listed devices. The dashboard uses HTTP inside the VPN and checks the source IP and Host. Never expose this listener to public networks or use an unrestricted reverse proxy. Device authorization is separate from dashboard access. Validate the host firewall again after any managed firewall reload. Disable and stop c5-radio.service and remove only its dedicated rules to retire the pilot. An unavailable receiver leaves reports unknown. Power down the board to stop sensing.

## Adding a room

Each C5 runs the same signed application. Give every board a separate protected provisioning folder, factory backup and random token. Reuse the public receiver trust anchor. Never clone a provisioned flash image. With the standalone receiver stopped or before its next restart, add an optional private `rooms.json` under the receiver configuration directory. An example with invented labels is

```json
{"default": "Area A", "second": "Area B"}
```

The first entry supplies the legacy `/state` response. Keep `default` first to preserve the original sensor there. Its token, release marker and firmware files remain at the configuration root. Each other ID resolves to `nodes/<id>/` with its own token, release marker and firmware files. IDs must start with a lowercase ASCII letter and contain only lowercase letters, digits, underscores or hyphens, up to 32 characters. Duplicate tokens stop startup. Restrict each directory and its files as for the original receiver. Update the private source allowlist when necessary. With no registry, the receiver supports the original one-device configuration.

The dashboard reads `/rooms` on the same private viewer endpoint. Each sensor has its own history, boot ID, freshness, threshold and trial selector. The stacked chart compares 30 seconds of receiver-relative history. Each trace shows multiples of its own threshold on a shared compressed scale. Pause or drag to inspect a one-second peak. A comparable second requires at least five samples spanning 450 ms per ready sensor. Three or more above-threshold samples in that second count as activity for that sensor. Shared means two or more active sensors, solo means exactly one. These totals exclude seconds without comparable readings from every sensor. Timing reflects network delivery and does not establish direction of travel. Results belong to the selected sensor. A label describes the board's location only. Neighboring spaces and shared radio paths can influence either trace.

Verify that the new slot starts offline while the original continues reporting, then check two advancing sequences, independent reboot behavior, mobile selection and power-only reconnection. Do not stage a release in another sensor's folder. To remove a node, remove its registry entry, restart the receiver and retire its token. Keep the original backup for each board separate.

### Guided room walk

Select at least two installed sensors in the dashboard. The first two are selected initially. All traces stay visible, but only selected sensors contribute to the walk. Keep the page visible and tap **I’m here** at each stop. Stand still for five seconds and walk in that room for nine. After one example per room, pick a room privately and repeat the movement. The page shows a guess before asking for the actual room. Repeat blind rounds and include misses and uncertain results. Discard rounds disturbed by someone else. Reloading or ending the walk clears examples and results.

Room estimates are experimental. For each selected sensor the page subtracts the still-period 65th percentile from the walking-period 65th percentile of the compressed threshold ratio, ignoring negative differences. It compares the direction of the resulting vector with the training examples by Euclidean distance after normalization. Weak responses, excessive distances and near ties yield no guess. Missing measurements can force a retry. Timing, distance and separation cutoffs are experimental. Score across independent sessions with varied routes before interpreting results. Room labels, feedback and prompt order are excluded from the classifier. Web audio is optional. Keep the screen awake if the browser cannot request a wake lock.
