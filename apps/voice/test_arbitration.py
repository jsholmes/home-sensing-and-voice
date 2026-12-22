import sqlite3
import unittest
from dataclasses import replace

from arbitration import Arbiter, Detection

ROOMS = {"mic-a": "studio", "mic-b": "hall", "mic-c": "hall"}
FIRST = Detection("a1", "mic-a", 1000, 1030, (2, 6, 10, 4, 2, 9, 3, 1), 90, 10)
ECHO = Detection("b1", "mic-b", 1010, 1020, (4, 12, 20, 8, 4, 18, 6, 2), 40, 10)
SECOND = replace(ECHO, request="b2", shape=(8, 1, 5, 9, 3, 1, 7, 2), quality=89)


class ArbitrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.arbiter = Arbiter(self.db, ROOMS, "demo", "boot1")

    def test_two_microphones_one_relative_step_later_better_mic_wins(self):
        replies = self.arbiter.replay([ECHO, FIRST])
        self.assertEqual(len(replies), 1)
        self.assertEqual(
            (replies[0].mic, replies[0].room, replies[0].level), ("mic-a", "studio", 60)
        )
        self.assertEqual(self.arbiter.level("hall"), 50)
        self.assertEqual(self.arbiter.level("studio"), 60)

    def test_retry_and_late_microphone_cannot_repeat_after_restart(self):
        self.arbiter.replay([FIRST])
        restarted = Arbiter(self.db, ROOMS, "demo", "boot1")
        for retry in [
            FIRST,
            replace(ECHO, request="new", received_ms=1401),
            replace(ECHO, request="retry"),
        ]:
            self.assertEqual(restarted.replay([retry]), [])
        self.assertEqual(restarted.level("studio"), 60)
        self.assertEqual(restarted.level("hall"), 50)

    def test_simultaneous_same_command_different_speakers(self):
        replies = self.arbiter.replay([FIRST, ECHO, SECOND])
        self.assertEqual(
            [(r.room, r.level) for r in replies], [("studio", 60), ("hall", 60)]
        )

    def test_repeated_command_and_room_change(self):
        again = replace(FIRST, request="repeat", heard_ms=1250, received_ms=1330)
        moved = replace(
            ECHO, request="next", heard_ms=2200, received_ms=2210, quality=90
        )
        replies = self.arbiter.replay([FIRST, again, moved])
        self.assertEqual(
            [(r.room, r.level) for r in replies],
            [("studio", 60), ("studio", 70), ("hall", 60)],
        )

    def test_ambiguity_conflict_or_unknown_target_clarifies_once(self):
        for i, hearing in enumerate(
            [
                replace(ECHO, quality=87),
                replace(ECHO, step=-10),
                replace(ECHO, target="unmapped"),
                replace(ECHO, target="studio"),
            ]
        ):
            with self.subTest(i=i):
                arbiter = Arbiter(self.db, ROOMS, "demo", "case" + str(i))
                replies = arbiter.replay([FIRST, hearing])
                self.assertEqual(len(replies), 1)
                self.assertTrue(replies[0].clarify)
                self.assertIsNone(replies[0].level)
                self.assertEqual(arbiter.replay([FIRST]), [])
                self.assertEqual(
                    (arbiter.level("studio"), arbiter.level("hall")), (50, 50)
                )

    def test_explicit_target_and_same_room_mics(self):
        result = self.arbiter.replay(
            [replace(FIRST, target="hall"), replace(ECHO, target="hall", quality=88)]
        )
        self.assertEqual((result[0].room, result[0].level), ("hall", 60))
        second = replace(SECOND, mic="mic-c", request="c1", quality=92)
        self.assertEqual(self.arbiter.replay([SECOND, second])[0].level, 70)

    def test_new_boot_and_other_site_do_not_share_capture_keys(self):
        self.arbiter.replay([FIRST])
        remote = Arbiter(self.db, ROOMS, "remote", "boot1")
        after = Arbiter(self.db, ROOMS, "demo", "boot2")
        self.assertEqual(remote.replay([FIRST])[0].level, 60)
        self.assertEqual(after.replay([FIRST])[0].level, 70)

    def test_bad_capture_or_stale_batch_never_acts(self):
        self.assertEqual(self.arbiter.replay([replace(FIRST, received_ms=1401)]), [])
        for bad in [
            replace(FIRST, mic="unknown"),
            replace(FIRST, shape=(1,) * 8),
            replace(FIRST, quality=101),
            replace(FIRST, received_ms=0),
            replace(FIRST, step=0),
        ]:
            with self.subTest(case=bad), self.assertRaises(ValueError):
                self.arbiter.replay([FIRST, bad])
        self.assertEqual(self.arbiter.level("studio"), 50)

    def test_weak_hearing_only_asks(self):
        self.assertTrue(self.arbiter.replay([ECHO])[0].clarify)
        self.assertEqual(self.arbiter.level("hall"), 50)

    def test_rollback_releases_both_capture_and_effect_for_retry(self):
        self.db.execute("""
            CREATE TRIGGER simulated_outage BEFORE UPDATE ON fake_lights
            BEGIN SELECT RAISE(ABORT,'offline'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.arbiter.replay([FIRST, ECHO])
        self.assertEqual(self.arbiter.level("studio"), 50)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM decisions").fetchone()[0], 0
        )
        self.db.execute("DROP TRIGGER simulated_outage")
        self.assertEqual(self.arbiter.replay([FIRST, ECHO])[0].level, 60)
        self.assertEqual(self.arbiter.replay([FIRST, ECHO]), [])

    def test_input_order_does_not_change_arbitration(self):
        from itertools import permutations

        for i, events in enumerate(permutations([FIRST, ECHO, SECOND])):
            other = Arbiter(self.db, ROOMS, "site" + str(i), "boot1")
            replies = other.replay(list(events))
            self.assertEqual(
                [(r.mic, r.level) for r in replies], [("mic-a", 60), ("mic-b", 60)]
            )

    def test_clamp_and_repeat_with_jitter(self):
        level = self.arbiter.replay([replace(FIRST, step=-95)])[0].level
        self.assertEqual(level, 0)
        self.assertEqual(
            self.arbiter.replay(
                [replace(FIRST, heard_ms=1080, received_ms=1100, request="retry")]
            ),
            [],
        )
        self.assertEqual(self.arbiter.level("studio"), 0)
