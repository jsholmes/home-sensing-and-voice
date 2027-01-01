# Decode one ODS packet format offline

Turn bytes in TI's documented format into points for the [radar explorer](radar-explorer.md). Every byte here is invented. Nothing opens a serial port, and no board has been tested.

After `make setup`, run this from the repository root.

```sh
.venv/bin/python -m apps.sensing.radar --ods --open
```

It writes `artifacts/radar-ods.html` with two scenes. Add `#ods@8` to the address for the doorway crossing or `#ods-faults@5.5` for damaged packets. The seven scenes on the default page are unchanged.

## Profile

| Item | Pinned value |
|---|---|
| Demo | 3D People Tracking 2.2.4, wall mount |
| Package | Radar Toolbox 2.20.00.05, mmWave SDK 3.5 |
| Board named by TI | IWR6843ISK-ODS with ES2.0 silicon and `ODS_6m_default.cfg` |
| Command port | 115200 baud. CP2105 "Enhanced" or XDS110 "Application/User UART". Not used here. |
| Data port | 921600 baud. CP2105 "Standard" or XDS110 "Auxiliary Data Port". The decoder expects these bytes. |

Sources, read on 31 December 2026:

- [Demo user guide](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/source/ti/examples/People_Tracking/3D_People_Tracking/docs/3d_people_tracking_user_guide.html) and [release notes](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/source/ti/examples/People_Tracking/3D_People_Tracking/docs/3d_people_tracking_release_notes.html)
- [Implementation guide](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/source/ti/examples/People_Tracking/docs/3D_people_tracking_demo_implementation_guide.pdf), for the 300-point wall-mount limit
- [UART format](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/docs/software_guides/Understanding_UART_Data_Output_Format.html) and [port roles](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/docs/hardware_guides/evm_setup_operational_modes.html). See also [SWRU546E §3.8](https://www.ti.com/lit/ug/swru546e/swru546e.pdf#page=29) for the Rev C bridge.
- TI's visualizer: [packets](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/tools/visualizers/Applications_Visualizer/common/parseFrame.py), [records](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/tools/visualizers/Applications_Visualizer/common/parseTLVs.py), [angles to axes](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/tools/visualizers/Applications_Visualizer/common/gui_common.py), [tilt](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/tools/visualizers/Applications_Visualizer/common/graph_utilities.py) and [baud rates](https://dev.ti.com/tirex/content/radar_toolbox_2_20_00_05/tools/visualizers/Applications_Visualizer/common/gui_parser.py)

**The bytes do not identify the board, demo or demo version.** They carry only a chip family and an SDK version. ISK, AOP and TI's overhead demo use the same record types, so check the installed firmware separately.

## Format

All values are little endian. A 40-byte header is followed by typed records (TLVs), each with an 8-byte type and length. Zero to 31 padding bytes bring the packet to a multiple of 32.

| Type | Record | Payload bytes | Use |
|---|---|---|---|
| 1020 | Points | 20 + 8 per point | Decoded |
| 1010 | Targets | 112 each | Length checked |
| 1011 | Target per point, for the previous packet | 1 each | Length checked |
| 1012 | Target height | 12 each | Length checked |
| 1021 | Presence | 4 | Length checked |

Any other type rejects the packet. That includes the out-of-box demo's Cartesian points (1 and 7).

The point record starts with five float32 scales: elevation (rad), azimuth (rad), Doppler (m/s), range (m) and SNR (ratio). Each point then holds int8 elevation, int8 azimuth, int16 Doppler, 16-bit range and uint16 SNR. Multiply each by its scale.

```text
Sensor axes: x right, y along the boresight, z up
x = range * cos(elevation) * sin(azimuth)
y = range * cos(elevation) * cos(azimuth)
z = range * sin(elevation)

Room axes, for downward tilt t and sensor height h
x' = x
y' = y cos(t) + z sin(t)
z' = h - y sin(t) + z cos(t)
```

This is TI's visualizer transform with no sideways tilt. Roll and sideways tilt are not supported.

### Where TI's sources disagree

| Question | Sources | Choice |
|---|---|---|
| Does a record's length include its own header? | Implementation guide says yes. UART format and visualizer say no. | No. A length that includes it fails the point count. |
| Padding | Release notes say 32 bits per record. UART format and visualizer say 32 bytes per packet. | 32 bytes per packet. Any record padding must be inside its length. |
| Target size | Implementation guide says 108. The others say 112. | 112 |
| Height record size | Demo guide lists 9. UART format and visualizer use 12. | 12 |
| Range sign | Demo guide says signed. The others say unsigned. | Reject values where it matters, 32768 and above. |

A wrong choice should show up as rejected packets. Check all five against real bytes before trusting live output.

## Faults

| Fault | Result |
|---|---|
| Noise or damage | Move on one byte and look for the next magic word. Never skip by a length that may be damaged. |
| Impossible length, count or profile | Rejected as soon as the header or a record header shows it. The remaining records must fit in some order, with room for the points and at most 31 padding bytes. |
| No point record, even with a count of zero | Rejected. TI does not say this means no points. Only a point record with its scales and no points is a fresh empty frame. |
| Unknown type, mismatched count or bad value | The whole packet is rejected |
| Bytes missing, so a packet runs into the next one | If the next boundary is recognizable, the decoder rejects the damaged packet and tries the next one |
| Repeated or lower packet number | Dropped. Counted as `duplicates` or `older`. |
| Source restarted | The caller runs `restart()` |
| End of stream | The caller runs `finish()`, which gives up on a cut packet and searches behind it |

A packet may be at most 8192 bytes, which is our limit. The decoder takes up to 4096 bytes at a time. Its 12288-byte input buffer limit includes any lookahead needed to check a possible header.

### Choices with a cost

- **Restarts are never guessed.** A replay, damage and a restart can all produce the same numbers. Without `restart()`, lower numbers are dropped and the view goes stale. A damaged number that is too high has the same effect until the stream passes it or the caller restarts.
- **Empty your own input before `restart()`.** It drops the decoder's partial bytes. Old bytes fed afterwards look like the new session, and a high old number then blocks the real one.
- **The magic word can be ordinary data.** It marks a new packet inside another only when the SDK version or the platform follows in its place, or when it crosses the end. The new packet need not be acceptable itself. A payload holding the same bytes looks like a swallowed packet, so the outer packet is refused.
- **Some good packets wait.** If a packet ends in a possible marker, it waits for up to 19 more bytes or a call to `finish()`.
- **Lost padding costs the packet.** The missing byte could equally have been in a point.
- **A cut packet can hold up the next ones** until its stated length arrives or `finish()` is called. This needs a length that its records could still fill.

Held packets keep their own time. Each has the `offset` of its first byte, and the caller looks up when that byte arrived. The fixture's `Source` shows how. A packet released 2 s late is therefore stale on arrival.

The explorer's **Invalid, rejected** count covers frames that reached its receiver. The decoder keeps its own counts in `rejects`, `duplicates`, `older` and `discarded`, which the page does not show. `rejects` counts magic words tried, so one damaged packet can add more than one.

## Verify

```sh
.venv/bin/python -m unittest apps.sensing.test_ods apps.sensing.test_radar -v
make demo-zones
make test
```

The known-answer packet was typed by hand from TI's tables, and its coordinates were worked out separately from the decoder. It is not TI sample data. Every two-way split of a stream with noise, damage, a repeat and a cut packet must match intact decoding, counters included.

## What this does not show

- **Agreement with real firmware.** No published sample packet was found. TI's server refused the `.cfg` file, so its settings and the scale values a board sends are unconfirmed.
- **Undetected damage.** Packets have no checksum, so a changed value that is still possible is accepted. `test_a_changed_value_can_go_unnoticed` shows one.
- **Two faults together.** If a packet is cut short and the next one has lost its magic word, or both its version and platform, nothing marks the boundary. Bytes of the next packet can then be read as points. The same can happen at `finish()` if the stream ends before either mark arrives.
- **A live restart signal.** Something outside the decoder must know that the source reopened.
- **Acquisition time.** The device clock cannot be compared with host time. A live adapter would have only the arrival time of a packet's first byte, which understates age.
- **Real scenes in the explorer.** Its receiver rejects a whole frame over 256 points or with any point outside the room, and the format allows 300. The fixture sends 4 packets a second. TI lists a 50 ms frame, or 20 a second.

Hardware acceptance stays separate. Follow the [commissioning gates](commissioning.md) after approval.

## Rollback

Remove `ods.py` and `ods_fixture.py` from `apps/sensing/radar`, `apps/sensing/test_ods.py` and this guide. Revert the `--ods` option in `__main__.py`, the `chosen` argument in `scenes.py` and the links in the explorer guide, commissioning guide and status page. Delete `artifacts/radar-ods.html` if you generated it.
