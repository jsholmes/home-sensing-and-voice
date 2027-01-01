import math
import struct
import unittest
from itertools import permutations

from apps.sensing.radar import ods_fixture
from apps.sensing.radar.__main__ import page
from apps.sensing.radar.ods import CHUNK, MAGIC, MAX_PACKET, MAX_POINTS, Decoder, Mount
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
        damaged = patch(b, 40, 0)
        self.cut = packet(4, [(0.0, 2.0, 0.0)] * 200)[:90] + KNOWN
        self.stream = b"\x02\x01\x04" + KNOWN[:50] + a + damaged + b + c + b"junk" + d + self.cut
        self.expected, self.intact = decode(self.stream)
        self.expected += self.intact.finish()

    def same(self, decoder: Decoder, got: list) -> None:
        self.assertEqual(got, self.expected)
        for name in ("duplicates", "older", "discarded", "rejects", "buffered"):
            self.assertEqual(getattr(decoder, name), getattr(self.intact, name), name)

    def test_every_two_way_split(self) -> None:
        self.assertEqual([p.number for p in self.expected], [1, 2, 3, 7])
        for cut in range(len(self.stream) + 1):
            decoder = Decoder()
            got = decoder.feed(self.stream[:cut])
            got += decoder.feed(self.stream[cut:])
            got += decoder.finish()
            self.same(decoder, got)

    def test_fixed_chunks_including_single_bytes(self) -> None:
        for size in (1, 2, 3, 7, 31, 32, 33, 97):
            decoder, got = Decoder(), []
            for i in range(0, len(self.stream), size):
                got += decoder.feed(self.stream[i : i + size])
            got += decoder.finish()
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
        self.rejected(patch(KNOWN, 12, 64), "packet length")
        for length in (0, 19, 35, 37, 0xFFFFFFFC):
            self.rejected(patch(KNOWN, 44, length), "tlv length")
        # 44 would be right only if the length counted the TLV's own header.
        self.rejected(patch(KNOWN, 44, 44), "point count")
        self.rejected(patch(KNOWN, 28, MAX_POINTS + 1), "point count")
        self.rejected(patch(KNOWN, 28, 1), "point count")  # Pads to the same total
        self.rejected(patch(KNOWN, 32, 0), "no points record")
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

    def test_records_may_come_in_any_order(self) -> None:
        points = [(0.0, 2.0, 0.0)] * 3
        extra = [tlv(1010, bytes(224)), tlv(1011, bytes(300)), tlv(1012, bytes(24)),
                 tlv(1021, bytes(4))]  # fmt: skip
        for count in range(5):
            data = packet(1, points, extra[:count])
            end = 40 + 28 + 8 * len(points)
            tail = data[end + sum(map(len, extra[:count])) :]
            for order in permutations([data[40:end], *extra[:count]]):
                got, decoder = decode(data[:40] + b"".join(order) + tail)
                self.assertEqual([len(p.points) for p in got], [3])
                self.assertEqual(decoder.discarded, 0)

    def test_only_an_explicit_point_record_can_be_empty(self) -> None:
        empty = packet(1, [])
        self.assertEqual(decode(empty)[0][0].points, ())
        self.rejected(patch(empty, 28, 3), "point count")
        bare = patch(patch(empty[:40], 12, 64), 32, 0) + bytes(24)
        self.rejected(bare, "no points record")
        presence = patch(empty[:40], 12, 64) + tlv(1021, bytes(4)) + bytes(12)
        self.rejected(presence, "packet length")  # Too short to hold a point record
        # The same size as an empty point packet, so only the record type gives it away
        index = empty[:40] + tlv(1011, bytes(20)) + bytes(28)
        self.rejected(index, "no points record")

    def test_omitted_points_do_not_refresh_the_cloud(self) -> None:
        source, rx = ods_fixture.Source(), Receiver()
        presence = patch(packet(2, [])[:40], 12, 64) + tlv(1021, bytes(4)) + bytes(12)
        for at, data in ((0, KNOWN[:20] + bytes(4) + KNOWN[24:]), (900, presence)):
            for frame in source.send(data, at):
                rx.receive(frame, at)
        self.assertEqual((rx.view(1000).age_ms, rx.view(1001).status), (1000, "stale"))

    def test_most_points(self) -> None:
        full = packet(1, [(0.0, 2.0, 0.0)] * MAX_POINTS)
        self.assertEqual(len(decode(full)[0][0].points), MAX_POINTS)


class RecoveryTest(unittest.TestCase):
    def test_lost_bytes_cost_only_the_damaged_packet(self) -> None:
        a, b, c = frames(1, 2, 3)
        for size in (1, 2, 7, 8, 9, 11, 12, 20, 39, 40, 41, 100):
            for at in range(len(a) - size + 1):
                self.assertEqual(numbers(a[:at] + a[at + size :] + b + c), [2, 3], (size, at))
        for cut in range(len(a)):
            self.assertEqual(numbers(a[:cut] + b + c), [2, 3], cut)

    def test_any_changed_header_byte_never_strands_later_packets(self) -> None:
        later = b"".join(frames(8, 9))
        for start in (KNOWN, packet(7, walk_points(8000), [tlv(1010, bytes(112))])):
            for i in [*range(20), *range(24, 48)]:  # 20 to 23 hold the packet number
                for flip in (0x01, 0x10, 0x20, 0x80, 0xFF):
                    bad = bytearray(start)
                    bad[i] ^= flip
                    self.assertEqual(numbers(bytes(bad) + later)[-2:], [8, 9], (i, flip))

    def test_impossible_total_is_refused_without_waiting(self) -> None:
        later = b"".join(frames(8, 9))
        self.assertEqual(numbers(patch(KNOWN, 12, MAX_PACKET) + later), [8, 9])
        two = packet(7, [(0.0, 2.0, 0.0)], [tlv(1010, bytes(112))])
        for head, total in (
            (KNOWN, 128), (KNOWN, MAX_PACKET), (two, 64), (two, 225), (two, MAX_PACKET + 32),
        ):  # fmt: skip
            _, decoder = decode(patch(head, 12, total)[:40])
            self.assertEqual(dict(decoder.rejects), {"packet length": 1}, total)
        # With more records the last record header settles the total.
        self.assertEqual(numbers(patch(two, 12, MAX_PACKET) + later), [8, 9])

    def test_a_following_packet_never_lends_its_bytes_as_points(self) -> None:
        # The next packet is itself refused, but it still shows where the first one ends.
        a, good, last = (packet(n, [(0.0, 2.0, 0.0)]) for n in (1, 2, 3))
        presence = patch(packet(2, [])[:40], 12, 64) + tlv(1021, bytes(4)) + bytes(12)
        refused = [presence, patch(good, 8, 0x03060000), patch(good, 16, 0xA1843)]
        refused += [patch(good, 12, total) for total in (0, 64, MAX_PACKET, 2**32 - 1)]
        refused += [patch(good, 28, 301), patch(good, 32, 0), patch(good, 36, 1)]
        for case, b in enumerate(refused):
            for cut in range(len(a)):
                self.assertEqual(numbers(a[:cut] + b + last), [3], (case, cut))
            data = a[:68] + b + last
            intact = decode(data)[1]
            for cut in range(len(data) + 1):
                decoder = Decoder()
                got = decoder.feed(data[:cut]) + decoder.feed(data[cut:])
                self.assertEqual([p.number for p in got], [3], (case, cut))
                self.assertEqual(decoder.rejects, intact.rejects, (case, cut))
            source, rx, seen = ods_fixture.Source(), Receiver(), []
            for at, part in ((0, a[:68]), (250, b), (500, last)):
                for frame in source.send(part, at):
                    rx.receive(frame, at)
                seen.append((rx.view(at).status, rx.frame and rx.frame.seq))
            self.assertEqual(seen, [("missing", None), ("missing", None), ("points", 3)])

    def test_a_boundary_with_both_marks_damaged_goes_unnoticed(self) -> None:
        # The known limit: nothing is left to tell this header from payload.
        a, b = packet(1, [(0.0, 2.0, 0.0)])[:68], packet(2, [])
        self.assertEqual(numbers(a + patch(patch(b, 8, 0), 16, 0)), [1])

    def test_impossible_record_is_refused_at_its_header(self) -> None:
        later = b"".join(frames(2, 3, 4))

        def start(points: int, records: int, *sizes: tuple[int, int]) -> bytes:
            head = struct.pack("<8s8I", MAGIC, 0x03050004, MAX_PACKET, 0xA6843, 1, 0,
                               points, records, 0)  # fmt: skip
            return head + b"".join(
                struct.pack("<II", kind, size) + bytes(size if i < len(sizes) - 1 else 0)
                for i, (kind, size) in enumerate(sizes)
            )

        for bad in (
            # At least 3277 payload bytes would remain for one optional record.
            # Only targets could be that long, and 29 leave 60 bytes of padding.
            start(0, 3, (1012, 4800)),
            start(300, 2, (1010, 8064)),  # No room for the points
            start(300, 2, (1010, 112)),  # Too much room: only the points are left
            start(0, 3, (1010, 8064), (1012, 0)),  # The points would end 32 bytes early
            start(5, 5, (1010, 8064)),  # No room for four more record headers
            start(0, 4, (1010, 112), (1012, 12)),  # Presence, index and points are small
        ):
            _, decoder = decode(bad)
            self.assertEqual(dict(decoder.rejects), {"packet length": 1}, bad[24:56])
            self.assertEqual(numbers(bad + later), [2, 3, 4])

    def test_lost_padding_is_noticed_wherever_the_bytes_are_split(self) -> None:
        a, b = frames(1, 2)
        for lost in range(1, 8):
            data = a[:-lost] + b
            for cut in range(len(data) + 1):
                decoder = Decoder()
                got = decoder.feed(data[:cut]) + decoder.feed(data[cut:])
                self.assertEqual([p.number for p in got], [2], (lost, cut))

    def test_finish_refuses_a_packet_that_swallowed_a_cut_one(self) -> None:
        a, b = frames(1, 2)
        other = patch(b, 8, 0x03060000)  # Only its platform is left to recognise
        for end, size, kept in (
            (b, 11, [1]), (b, 12, []), (b, 39, []), (other, 19, [1]), (other, 20, []),
        ):  # fmt: skip
            got, decoder = decode(a[: len(a) - size] + end[:size])
            self.assertEqual(got, [])
            self.assertEqual([p.number for p in decoder.finish()], kept, size)

    def test_finish_keeps_nothing(self) -> None:
        _, decoder = decode(b"noise" + MAGIC[:3])
        self.assertEqual((decoder.finish(), decoder.buffered, decoder.discarded), ([], 0, 8))

    def test_one_large_feed(self) -> None:
        data = b"".join(frames(*range(60)))
        self.assertGreater(len(data), 2 * CHUNK)
        self.assertEqual(numbers(data), list(range(60)))

    def test_finish_recovers_packets_behind_a_cut_one(self) -> None:
        cut = packet(6, [(0.0, 2.0, 0.0)] * 200)[:90]
        got, decoder = decode(cut + KNOWN)
        self.assertEqual(got, [])  # The cut packet may still be arriving
        self.assertEqual([(p.number, p.offset) for p in decoder.finish()], [(7, 90)])
        self.assertEqual((dict(decoder.rejects), decoder.buffered), ({"cut short": 1}, 0))
        self.assertEqual(decoder.finish(), [])

    def test_recovery_after_silence_keeps_the_original_time(self) -> None:
        for release in ("more bytes", "finish"):
            source, rx = ods_fixture.Source(), Receiver()
            cut = packet(6, [(0.0, 2.0, 0.0)] * 200)[:90]
            self.assertEqual(source.send(cut + KNOWN, 0), [])
            got = source.finish() if release == "finish" else source.send(bytes(2000), 2000)
            self.assertEqual([f["acquired_ms"] for f in got], [0], release)
            self.assertEqual(rx.receive(got[0], 2000), "accepted")
            self.assertEqual((rx.view(2000).status, rx.view(2000).age_ms), ("stale", 2000))

    def test_offsets_count_every_byte_ever_fed(self) -> None:
        a, b = frames(1, 2)
        decoder = Decoder()
        got = decoder.feed(b"noise" + a)
        decoder.feed(b[:50])
        decoder.restart()
        got += decoder.feed(b)
        self.assertEqual([p.offset for p in got], [5, 5 + len(a) + 50])

    def test_a_changed_value_can_go_unnoticed(self) -> None:
        # No checksum: one flipped range bit is a different, valid point.
        (got,), decoder = decode(KNOWN[:72] + b"\x01" + KNOWN[73:])
        self.assertEqual((got.points[0].y, decoder.rejects.total()), (3 + 1 / 256, 0))

    def test_lookahead_stays_within_the_buffer_limit(self) -> None:
        # The last eight index IDs match the marker. With a damaged version behind it,
        # only the platform can settle it, which takes the longest.
        full = packet(1, [(0.0, 2.0, 0.0)] * MAX_POINTS, [
            tlv(1010, bytes(112 * 50)), tlv(1011, bytes(100) + MAGIC),
        ])
        self.assertEqual(len(full), MAX_PACKET)
        damaged = patch(KNOWN, 8, 0x03060000)
        decoder = Decoder()
        self.assertEqual(decoder.feed(full + damaged[8:19]), [])
        self.assertEqual(decoder.buffered, MAX_PACKET + 11)
        got = decoder.feed((damaged[19:] + KNOWN).ljust(CHUNK, b"\0"))
        self.assertEqual([(p.number, p.offset) for p in got], [(7, MAX_PACKET - 8 + 96)])
        self.assertEqual(decoder.peak, MAX_PACKET + CHUNK)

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


class MarkerInPayloadTest(unittest.TestCase):
    """The magic word is also eight legal payload bytes."""

    def test_as_a_point(self) -> None:
        later = frames(8)[0]
        for at in (68, 76):
            data = KNOWN[:at] + MAGIC + KNOWN[at + 8 :]
            (got,), decoder = decode(data)
            self.assertEqual((len(got.points), decoder.discarded), (2, 0))
            self.assertEqual(numbers(data + later), [7, 8])

    def test_as_index_ids_even_at_the_very_end(self) -> None:
        points = [(0.0, 2.0, 0.0)] * 2
        later = frames(2)[0]
        for ids, ready in ((MAGIC + bytes(28), 1), (bytes(28) + MAGIC, 0)):
            data = packet(1, points, [tlv(1011, ids)])
            self.assertEqual(len(data), 128)  # No padding
            got, decoder = decode(data)
            # At the end it could be a swallowed packet, so wait for what follows.
            self.assertEqual(len(got), ready)
            self.assertEqual([p.number for p in got + decoder.finish()], [1])
            self.assertEqual(numbers(data + later), [1, 2])

    def test_partial_marker_at_the_end(self) -> None:
        later = frames(2)[0]
        for size in range(1, 8):
            ids = bytes(36 - size) + MAGIC[:size]
            data = packet(1, [(0.0, 2.0, 0.0)] * 2, [tlv(1011, ids)])
            self.assertEqual(numbers(data + later), [1, 2], size)
            got, decoder = decode(data)
            self.assertEqual([p.number for p in got + decoder.finish()], [1], size)

    def test_a_whole_valid_header_in_a_payload_is_taken_as_a_packet(self) -> None:
        # Identical to swallowing the next packet, so the outer one is refused.
        data = packet(1, [(0.0, 2.0, 0.0)] * 2, [tlv(1011, KNOWN)])
        got, decoder = decode(data + frames(8)[0])
        self.assertEqual([p.number for p in got], [7, 8])
        self.assertEqual(dict(decoder.rejects), {"overlap": 1})


class OrderTest(unittest.TestCase):
    def check(self, order: tuple, expected: list[int], duplicates: int, older: int) -> None:
        got, decoder = decode(b"".join(frames(*order)))
        self.assertEqual([p.number for p in got], expected)
        self.assertEqual({p.session for p in got}, {1})
        self.assertEqual((decoder.duplicates, decoder.older), (duplicates, older))

    def test_replayed_packets_are_never_a_restart(self) -> None:
        self.check((1, 2, 3, 1, 2, 3, 4), [1, 2, 3, 4], 1, 2)
        self.check((15, 16, 17, 18, 15, 16, 19), [15, 16, 17, 18, 19], 0, 2)
        self.check((50, 0, 1, 2, 51), [50, 51], 0, 3)
        a, b, c, bad = frames(50, 0, 1, 2)
        self.assertEqual(numbers(a + b + patch(bad, 40, 0) + c), [50])

    def test_restart_is_explicit_and_drops_old_partial_bytes(self) -> None:
        a, b = frames(9, 3)
        decoder = Decoder()
        decoder.feed(a + b[:60])
        decoder.restart()
        self.assertEqual([(p.session, p.number) for p in decoder.feed(b)], [(2, 3)])
        self.assertEqual(decoder.discarded, 60)

    def test_a_damaged_high_number_blocks_until_restart(self) -> None:
        high, later = patch(KNOWN, 20, 2**32 - 1), b"".join(frames(8, 9))
        got, decoder = decode(high + later)
        self.assertEqual((len(got), decoder.older), (1, 2))
        decoder.restart()
        self.assertEqual([p.number for p in decoder.feed(later)], [8, 9])

    def test_old_bytes_fed_after_restart_look_new(self) -> None:
        # The caller must empty its own input first. This is what happens if not.
        old, new = frames(50, 0)
        decoder = Decoder()
        decoder.restart()
        self.assertEqual([p.number for p in decoder.feed(old + new)], [50])
        self.assertEqual(decoder.older, 1)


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
        self.assertEqual(replay(ODS_SCENES[1])[0][-1]["session"], "run-2")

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
