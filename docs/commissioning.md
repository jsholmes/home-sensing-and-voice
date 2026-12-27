# Rehearse the doorway trial

The first question is whether a second signal can rule out passersby without
losing real crossings. Run `make setup`, `make test` and `make demo-zones`.
The [scorer](../apps/sensing/doorway.py) uses the same twelve invented episodes
for all three comparisons. Change the assumed timing with

```sh
.venv/bin/python -m apps.sensing.doorway --pair-s 6 --review-s 3
```

Each observed camera off-to-on transition proposes a crossing. Radar or CSI
can corroborate one within five seconds in either direction. Neither can
recover a camera blind spot. A fresh activation needs a prior off state.
Held-on and reconnecting-on cases test different failures. Reviewers supply
direction and a time interval with three seconds of slack. Extra claims are
false matches. Overlapping assignments stay ambiguous. Report blind time and
outcomes lost to outages alongside misses. The example windows are placeholders.
Keep review labels independent and measure clock offset and buffering before
choosing windows on a separate calibration set.

These are source transitions, **not** the [polled HA display](../apps/sensing/README.md#zone-evidence-pilot).
That view can miss short pulses and reports past event ends. A real trial
needs a separate timestamped transition stream with explicit outages and
monotonic arrival times. No sensor performance follows from these fixtures.

## Offline configuration checks

The default suite renders the real Jinja file with simulated HA functions.
For additional checks, install optional tools in separate disposable environments.
These versioned commands download packages. The checks use in-memory HA states
and synthetic Wi-Fi settings. They never compile or flash firmware.

```sh
scratch=$(mktemp -d)
uv venv --python 3.14.9 "$scratch/ha"
uv pip install --python "$scratch/ha/bin/python" homeassistant==2026.12.3
"$scratch/ha/bin/python" apps/sensing/check_ha.py
uv venv --python 3.12 "$scratch/esp"
uv pip install --python "$scratch/esp/bin/python" esphome==2026.12.2
cp apps/sensing/c5.example.yaml "$scratch/"
printf 'trial_ssid: "synthetic-example"\ntrial_password: "offline-example-only"\n' > "$scratch/secrets.yaml"
"$scratch/esp/bin/esphome" config "$scratch/c5.example.yaml"
```

## Bench sequence after approval

Obtain explicit approval before changing systems, powering sensors for a trial,
flashing or collecting measurements. Agree on participants, visible stop
controls and the test window. Use an isolated bench and synthetic targets
first. Keep inventory, configuration, samples, logs and reviews outside Git.
Leave raw recording disabled. Stop on unexpected retention or network traffic.

1. **Identify the boards before choosing firmware.** Record PCB and module
   markings, silicon revision, existing image and recovery procedure privately.
   Confirm a data cable, available host ports and adequate power. Stop if
   the revision, power path or rollback is uncertain.
2. **Start with one C5.** The [DevKitC-1 guide](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32c5/esp32-c5-devkitc-1/user_guide.html)
   lists the N8R8 with 8 MB flash and 8 MB PSRAM. Distinguish USB-to-UART
   from native USB on the matching revision. The [example](../apps/sensing/c5.example.yaml)
   selects the [C5 variant and 8 MB flash](https://esphome.io/components/esp32/).
   It has no API or OTA service. For an approved trial, use a private copy
   and separately configure encrypted local telemetry.
3. **Establish the CSI baseline.** [ESPectre](https://esphome.io/components/espectre/)
   requires ESP-IDF 5.5.3 or newer on C5. Use 2.4 GHz first. It generates
   traffic, disables power saving and changes Wi-Fi aggregation. Keep the
   node dedicated. Check calibration, accepted packets and missing slots
   during stillness, walking, adjacent motion and link loss. Treat warm-up,
   zero usable traffic, stale diagnostics and reconnection as unknown.
   Motion changes alone cannot supply a heartbeat. A private adapter must
   attach the acquisition time of each validated state. Check that repeated
   equal samples still arrive. Defer 5 GHz until measured separately.
4. **Test radar independently.** The [IWR6843ISK-ODS](https://www.ti.com/tool/IWR6843ISK-ODS)
   supports processed point clouds over USB. For **Rev C** see
   [SWRU546E chapter 3](https://www.ti.com/lit/ug/swru546e/swru546e.pdf#page=29),
   especially §3.8 for modular mode, J5 and two virtual UARTs. Verify
   revision-specific routing and identify CLI and data ports by role.
   Match the ODS antenna, silicon, [demo](https://dev.ti.com/tirex/explore/),
   configuration, serial rates and frame/TLV specification as a set.
   Reject unknown layouts. Check frame length, sequence gaps, reconnect,
   axes and zone boundaries with measured landmarks. A serial decoder and
   calibration are still required. Never interpret a missing point as vacancy.
   Raw ADC capture and external power modifications are outside this trial.
5. **Run matched trials.** Test both directions, a passerby, two simultaneous
   crossings, stillness, a fan, held signals and a disconnected source.
   Verify offline startup, outage to unknown and recovery without phantom
   activation. Compare errors and coverage on the same held-out episodes.
   Reject improvements that only discard hard cases. If needed later, try
   [Espressif's sender and receiver](https://github.com/espressif/esp-csi/tree/master/examples/get-started)
   on one channel before expanding to multiple independent receivers.
   Separate boards do not provide a shared phase clock.

Stop on clock drift, stale positives, unexplained outages or interference with
voice. Disable trial inputs, disconnect the bench devices, restore approved
prior configuration and verify the [display rollback](../apps/sensing/README.md#zone-evidence-pilot).
Use the agreed deletion procedure for any temporary trial data. No part of this
trial identifies a person, estimates sleep or authorizes an action.
