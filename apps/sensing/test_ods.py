import math
import struct
import unittest

from apps.sensing.radar.__main__ import page
from apps.sensing.radar.ods import CHUNK, MAX_PACKET, MAX_POINTS, Decoder, Mount
from apps.sensing.radar.ods_fixture import MOUNT, ODS_SCENES, packet, tlv, walk_points
from apps.sensing.radar.scenes import SCENES, cloud, payload, rehearse, replay
from apps.sensing.radar.stream import Receiver

# Typed by hand from TI's field tables, without the fixture encoder.
KNOWN = bytes.fromhex(
    "0201040306050807"  # Magic
    "04000503"  # SDK 3.5.0.4
    "60000000"  # 96 bytes: 40 header + 8 + 20 + 2 * 8 = 84, padded to 96
    "43680a00"  # 0xA6843
    "07000000"  # Frame 7
    "39300000"  # 12345 cycles
    "02000000"  # 2 points
    "01000000"  # 1 TLV
    "00000000"  # Subframe 0
    "fc030000" "24000000"  # Type 1020, 36 payload bytes
    "0000803c" "0000003d" "0000003e" "0000803b" "0000003f"
    # Units: 1/64 rad, 1/32 rad, 1/8 m/s, 1/256 m, 1/2
    "00" "00" "0000" "0003" "0a00"  # 3 m straight ahead
    "f0" "10" "f8ff" "0002" "1400"  # 2 m, 0.25 rad down, 0.5 rad right, -1 m/s
    "000000000000000000000000"
)  # fmt: skip


def frames(*numbers: int) -> list[bytes]:
    return [packet(n, walk_points(6000 + 250 * i)) for i, n in enumerate(numbers)]


def patch(data: bytes, offset: int, value: int) -> bytes:
    return data[:offset] + struct.pack("<I", value) + data[offset + 4 :]


def decode(data: bytes) -> tuple[list, Decoder]:
    decoder = Decoder()
    return decoder.feed(data), decoder


def numbers(data: bytes) -> list[int]:
    return [p.number for p in decode(data)[0]]


class KnownAnswerTest(unittest.TestCase):
    def test_hand_written_bytes_match_hand_computed_values(self) -> None:
        (got,), _ = decode(KNOWN)
        self.assertEqual((got.session, got.number, got.cycles), (1, 7, 12345))
        ahead, side = got.points
        self.assertEqual((ahead.x, ahead.y, ahead.z), (0, 3, 0))
        self.assertEqual((ahead.doppler, ahead.snr, side.doppler, side.snr), (0, 5, -1, 10))
        # 2 sin.5 cos.25, 2 cos.5 cos.25, -2 sin.25 from a table of sines
        for value, expected in zip((side.x, side.y, side.z), (0.929042, 1.700602, -0.494808)):
            self.assertAlmostEqual(value, expected, places=5)

    def test_mount_tilts_down_then_raises(self) -> None:
        (got,), _ = decode(KNOWN)
        # 3 m ahead, tilted down 30 degrees from 2 m: y = 3 cos30, z = 2 - 3 sin30
        room = Mount(2.0, 30.0).room(got.points[0])
        for value, expected in zip(room, (0, 2.598076, 0.5)):
            self.assertAlmostEqual(value, expected, places=5)
        for bad in ((math.nan, 0), (2, math.inf), (-1, 0), (2, 91)):
            with self.assertRaises(ValueError):
                Mount(*bad)

    def test_fixture_encoder_agrees_within_quantization(self) -> None:
        for at in (5000, 8000, 11_000):
            (got,), _ = decode(packet(1, walk_points(at)))
            for point, want in zip(got.points, cloud(at), strict=True):
                for value, axis in zip(MOUNT.room(point), "xyz"):
                    self.assertAlmostEqual(value, want[axis], delta=0.04)


class SplitTest(unittest.TestCase):
    def setUp(self) -> None:
        a, b, c, d = frames(1, 2, 2, 3)
        damaged = patch(b, 20, 0)
        self.stream = b"\x02\x01\x04" + KNOWN[:50] + a + damaged + b + c + b"junk" + d
        self.expected, self.intact = decode(self.stream)

    def same(self, decoder: Decoder, got: list) -> None:
        self.assertEqual(got, self.expected)
        for name in ("duplicates", "withheld", "discarded", "rejects", "session"):
            self.assertEqual(getattr(decoder, name), getattr(self.intact, name), name)

    def test_every_two_way_split(self) -> None:
        self.assertEqual([p.number for p in self.expected], [1, 2, 3])
        for cut in range(len(self.stream) + 1):
            decoder = Decoder()
            got = decoder.feed(self.stream[:cut])
            got += decoder.feed(self.stream[cut:])
            self.same(decoder, got)

    def test_fixed_chunks_including_single_bytes(self) -> None:
        for size in (1, 2, 3, 7, 31, 32, 33, 97):
            decoder, got = Decoder(), []
            for i in range(0, len(self.stream), size):
                got += decoder.feed(self.stream[i : i + size])
            self.same(decoder, got)


class RejectTest(unittest.TestCase):
    def rejected(self, bad: bytes, reason: str) -> None:
        good = frames(9)[0]
        got, decoder = decode(bad + good)
        self.assertEqual([p.number for p in got], [9], reason)
        self.assertEqual(dict(decoder.rejects), {reason: 1})
        self.assertEqual(decoder.discarded, len(bad))

    def test_unsupported_profiles(self) -> None:
        for offset, value in (
            (8, 0x03060000), (8, 0x05050000), (16, 0xA1843), (16, 0xA6432), (36, 1),
        ):  # fmt: skip
            self.rejected(patch(KNOWN, offset, value), "profile")
        # Out-of-box SDK points (1), 3D spherical (1000) and low-power points (301)
        for kind in (1, 7, 301, 1000, 0, 0xFFFFFFFF):
            self.rejected(patch(KNOWN, 40, kind), "tlv type")

    def test_impossible_lengths(self) -> None:
        # A bad length is refused from the header alone, without waiting for it.
        for total in (0, 8, 32, 95, 97, MAX_PACKET + 32, 0xFFFFFFE0):
            self.rejected(patch(KNOWN, 12, total), "packet length")
            _, decoder = decode(patch(KNOWN, 12, total)[:40])
            self.assertEqual(dict(decoder.rejects), {"packet length": 1}, total)
        self.rejected(patch(KNOWN, 12, 64), "tlv length")
        for length in (0, 19, 35, 37, 0xFFFFFFFF):
            self.rejected(patch(KNOWN, 44, length), "tlv length")
        # 44 would be right only if the length counted the TLV's own header.
        self.rejected(patch(KNOWN, 44, 44), "point count")
        self.rejected(patch(KNOWN, 28, MAX_POINTS + 1), "point count")
        self.rejected(patch(KNOWN, 28, 1), "point count")
        self.rejected(patch(KNOWN, 32, 0), "packet length")
        self.rejected(patch(KNOWN, 32, 6), "tlv count")

    def test_bad_values_reject_the_whole_packet(self) -> None:
        for offset in range(48, 68, 4):
            for unit in (math.nan, math.inf, 0.0, -1.0):
                bad = KNOWN[:offset] + struct.pack("<f", unit) + KNOWN[offset + 4 :]
                self.rejected(bad, "point value")
        behind = KNOWN[:69] + b"\x7f" + KNOWN[70:]  # 127/32 rad is behind the sensor
        self.rejected(behind, "point value")
        # TI calls range signed in one place and unsigned in another.
        self.rejected(KNOWN[:73] + b"\x80" + KNOWN[74:], "point value")

    def test_recognised_tlvs_are_length_checked_and_not_points(self) -> None:
        extra = [tlv(1010, bytes(224)), tlv(1011, bytes(3)), tlv(1012, bytes(24)),
                 tlv(1021, bytes(4))]  # fmt: skip
        got, _ = decode(packet(1, [], extra))
        self.assertEqual(got[0].points, ())
        for kind, size in ((1010, 108), (1012, 9), (1021, 1), (1011, MAX_POINTS + 1)):
            self.rejected(packet(1, [], [tlv(kind, bytes(size))]), "tlv length")
        self.rejected(packet(1, [], [tlv(1021, bytes(4))] * 2), "tlv type")

    def test_missing_points_are_not_an_empty_room(self) -> None:
        none = packet(1, [])
        self.assertEqual(decode(none)[0][0].points, ())
        self.rejected(patch(none, 28, 3), "point count")

    def test_most_points(self) -> None:
        full = packet(1, [(0.0, 2.0, 0.0)] * MAX_POINTS)
        self.assertEqual(len(decode(full)[0][0].points), MAX_POINTS)


class RecoveryTest(unittest.TestCase):
    def test_truncation_at_every_byte_recovers_the_next_packet(self) -> None:
        a, b, c = frames(1, 2, 3)
        for cut in range(len(a)):
            # Losing under 8 bytes of padding takes the start of the next packet's
            # magic word instead, so the first survives and the second is lost.
            kept = 1 if cut > len(a) - 8 else 2
            self.assertEqual(numbers(a[:cut] + b + c), [kept, 3], cut)

    def test_any_lost_byte_recovers_within_two_packets(self) -> None:
        a, b, c = frames(1, 2, 3)
        for lost in range(len(a)):
            self.assertEqual(numbers(a[:lost] + a[lost + 1 :] + b + c)[-1], 3, lost)

    def test_any_changed_header_byte_never_blocks_later_packets(self) -> None:
        filler = b"".join(frames(*range(2, 60)))
        for i in range(48):
            bad = bytearray(KNOWN)
            bad[i] ^= 0xFF
            self.assertEqual(numbers(bytes(bad) + filler)[-1], 59, i)

    def test_buffer_stays_bounded(self) -> None:
        self.assertEqual((MAX_POINTS, MAX_PACKET, CHUNK), (300, 8192, 4096))
        stuck = patch(KNOWN, 12, MAX_PACKET)
        for noise in (bytes(50_000), KNOWN[:8] * 6000, stuck * 500, KNOWN[:40] * 1000):
            decoder = Decoder()
            for i in range(0, len(noise), 1000):
                decoder.feed(noise[i : i + 1000])
                self.assertLess(decoder.buffered, MAX_PACKET)
            decoder.feed(noise)
            self.assertLessEqual(decoder.peak, MAX_PACKET + CHUNK)
            decoder.feed(bytes(MAX_PACKET))
            self.assertEqual([p.number for p in decoder.feed(KNOWN)], [7])


class OrderTest(unittest.TestCase):
    def sessions(self, *order: int) -> list[tuple[int, int]]:
        return [(p.session, p.number) for p in decode(b"".join(frames(*order)))[0]]

    def test_duplicates_are_dropped(self) -> None:
        got, decoder = decode(b"".join(frames(4, 4, 4, 5)))
        self.assertEqual([p.number for p in got], [4, 5])
        self.assertEqual(decoder.duplicates, 2)

    def test_restart_needs_two_consecutive_lower_numbers(self) -> None:
        self.assertEqual(self.sessions(50, 51, 0, 1, 2), [(1, 50), (1, 51), (2, 1), (2, 2)])
        self.assertEqual(self.sessions(50, 51, 7, 52), [(1, 50), (1, 51), (1, 52)])
        self.assertEqual(self.sessions(50, 0, 50, 1, 51), [(1, 50), (1, 51)])
        self.assertEqual(self.sessions(50, 0, 2, 3), [(1, 50), (2, 3)])

    def test_corrupt_high_number_does_not_block_the_stream(self) -> None:
        self.assertEqual(self.sessions(5, 2**32 - 1, 6, 7), [(1, 5), (1, 2**32 - 1), (2, 7)])

    def test_caller_can_declare_a_restart_and_drop_partial_bytes(self) -> None:
        a, b = frames(9, 3)
        decoder = Decoder()
        decoder.feed(a + b[:60])
        decoder.restart()
        self.assertEqual([(p.session, p.number) for p in decoder.feed(b)], [(2, 3)])
        self.assertEqual(decoder.discarded, 60)


class ExplorerTest(unittest.TestCase):
    def test_clean_bytes_render_and_support_the_crossing(self) -> None:
        clean, _ = ODS_SCENES
        decoded, ticks = replay(clean)
        self.assertEqual(len(decoded), 64)
        self.assertEqual({t["status"] for t in ticks[1:]}, {"points"})
        self.assertEqual(ticks[-1]["rejected"] + ticks[-1]["skipped"], 0)
        self.assertEqual(rehearse(clean), "found")
        self.assertEqual(len(decoded[32]["points"]), 14)

    def test_faults_become_unknown_then_recover(self) -> None:
        ticks = replay(ODS_SCENES[1])[1]
        changes = [(i / 4, t["status"]) for i, t in enumerate(ticks)
                   if not i or t["status"] != ticks[i - 1]["status"]]  # fmt: skip
        self.assertEqual(changes, [(0, "missing"), (0.25, "points"), (5, "stale"),
                                   (6.25, "points")])  # fmt: skip
        self.assertEqual(ticks[-1]["restarts"], 1)

    def test_decoded_frames_still_pass_through_the_receiver(self) -> None:
        arrived, frame = ODS_SCENES[0].deliveries[0]
        self.assertEqual(Receiver().receive(frame, arrived), "accepted")

    def test_existing_page_is_unchanged_and_ods_page_is_separate(self) -> None:
        self.assertEqual(payload(), payload(SCENES))
        self.assertNotIn('"key":"ods"', page())
        html = page(ODS_SCENES)
        self.assertEqual(html, page(ODS_SCENES))
        self.assertIn('"key":"ods"', html)


if __name__ == "__main__":
    unittest.main()
