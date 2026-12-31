import math
import unittest
from dataclasses import FrozenInstanceError

from apps.sensing.behavior.transitions import TransitionDetector

ASLEEP = {"present": True, "eyes": "closed", "moving": False}
AWAKE = {"present": True, "eyes": "open", "moving": False}
STIRRING = {"present": True, "eyes": "closed", "moving": True}
FACE_HIDDEN = {"present": True, "eyes": "unknown", "moving": False}
EMPTY = {"present": False, "eyes": "unknown", "moving": False}
BLOCKED = {"quality": "blocked", "present": None, "eyes": "unknown", "moving": None}


class Feed:
    """Synthetic 1 Hz source with a clock and sequence that tests can bend."""

    def __init__(self):
        self.detector = TransitionDetector()
        self.at, self.epoch, self.seq = 1000.0, 0, 0
        self.events = []

    def send(self, cues, **changes):
        sample = {"at": self.at, "epoch": self.epoch, "seq": self.seq, "quality": "ok"}
        result = self.detector.observe(**(sample | cues | changes))
        if result.event:
            self.events.append(result.event)
        return result

    def run(self, cues, samples, step=1.0):
        for _ in range(samples):
            self.at += step
            self.seq += 1
            result = self.send(cues)
        return result


class TransitionTest(unittest.TestCase):
    def setUp(self):
        self.feed = Feed()

    def napping(self):
        """Leave the detector in a silently established nap."""
        self.assertEqual(self.feed.run(ASLEEP, 121).state, "possible_nap")
        self.assertEqual(self.feed.events, [])

    def awake(self):
        self.assertEqual(self.feed.run(AWAKE, 31).state, "possible_awake")
        self.assertEqual(self.feed.events, [])

    # Confirmation and events

    def test_first_state_is_a_silent_baseline(self):
        early = self.feed.run(ASLEEP, 120)
        self.assertEqual(
            (early.state, early.reason, early.candidate, early.evidence_s, early.since),
            ("unknown", "confirming", "possible_nap", 119.0, None),
        )
        result = self.feed.run(ASLEEP, 1)
        self.assertEqual(
            (result.state, result.reason, result.candidate, result.evidence_s),
            ("possible_nap", "supported", None, 120.0),
        )
        self.assertEqual((result.event, result.since), (None, 1001.0))

    def test_awake_nap_wake_reports_each_event_once_with_backdated_start(self):
        self.awake()
        pending = self.feed.run(ASLEEP, 120)
        self.assertEqual(
            (pending.state, pending.candidate), ("possible_awake", "possible_nap")
        )
        nap = self.feed.run(ASLEEP, 1)
        self.assertEqual((nap.event, nap.since), ("nap", 1032.0))
        self.assertIsNone(self.feed.run(ASLEEP, 1).event)

        pending = self.feed.run(AWAKE, 30)
        self.assertEqual(
            (pending.state, pending.candidate), ("possible_nap", "possible_awake")
        )
        wake = self.feed.run(AWAKE, 1)
        self.assertEqual((wake.event, wake.since), ("wake", 1154.0))
        self.feed.run(AWAKE, 60)
        self.assertEqual(self.feed.events, ["nap", "wake"])

    def test_first_nap_after_confirmed_empty(self):
        self.assertEqual(self.feed.run(EMPTY, 11).state, "empty")
        self.assertEqual(self.feed.run(FACE_HIDDEN, 5).reason, "eyes_unknown")
        arrived = self.feed.run(ASLEEP, 1)
        self.assertEqual((arrived.state, arrived.since), ("unknown", None))
        self.assertEqual(self.feed.run(ASLEEP, 120).event, "nap")

    def test_nap_after_brief_or_interrupted_empty_view_is_silent(self):
        for name, before in (
            ("not confirmed", [(EMPTY, 10)]),
            ("arrival unseen", [(EMPTY, 11), (BLOCKED, 1)]),
            ("blocked after arrival", [(EMPTY, 11), (ASLEEP, 5), (BLOCKED, 1)]),
        ):
            with self.subTest(name):
                feed = Feed()
                for cues, samples in before:
                    feed.run(cues, samples)
                self.assertEqual(feed.run(ASLEEP, 121).state, "possible_nap")
                self.assertEqual(feed.events, [])

    def test_empty_interval_restarts_after_a_visitor(self):
        self.feed.run(EMPTY, 11)
        self.feed.run(FACE_HIDDEN, 5)
        result = self.feed.run(EMPTY, 1)
        self.assertEqual((result.state, result.since), ("empty", self.feed.at))

    # Motion and ambiguous cues

    def test_motion_alone_never_wakes(self):
        self.napping()
        result = self.feed.run(STIRRING, 5)
        self.assertEqual(
            (result.state, result.reason, result.evidence_s, result.since),
            ("possible_nap", "moving", 0.0, 1001.0),
        )
        self.assertEqual(self.feed.events, [])
        self.assertEqual(self.feed.run(AWAKE, 31).event, "wake")

    def test_prolonged_movement_drops_the_baseline_without_waking(self):
        for moving in (True, None):
            self.feed = Feed()
            self.napping()
            result = self.feed.run(ASLEEP | {"moving": moving}, 31)
            self.assertEqual((result.state, result.since), ("unknown", None))
            self.assertEqual(self.feed.run(AWAKE, 31).state, "possible_awake")
            self.assertEqual(self.feed.events, [])

    def test_twitch_keeps_a_nap_but_restarts_one_being_confirmed(self):
        self.feed.run(ASLEEP, 100)
        self.feed.run(STIRRING, 1)
        self.assertEqual(self.feed.run(ASLEEP, 120).state, "unknown")
        self.assertEqual(self.feed.run(ASLEEP, 1).state, "possible_nap")
        self.feed.run(STIRRING, 1)
        self.assertEqual(self.feed.run(ASLEEP, 1).state, "possible_nap")
        self.assertEqual(self.feed.events, [])

    def test_quiet_open_eyes_are_awake_and_a_blink_is_not_a_nap(self):
        self.awake()
        self.assertEqual(self.feed.run(ASLEEP, 1).state, "possible_awake")
        self.assertEqual(self.feed.run(AWAKE, 1).state, "possible_awake")
        self.assertEqual(self.feed.events, [])

    def test_brief_eye_opening_does_not_wake(self):
        self.napping()
        self.feed.run(AWAKE, 30)
        self.assertEqual(self.feed.run(ASLEEP, 1).state, "possible_nap")
        self.feed.run(AWAKE, 30)
        self.assertEqual(self.feed.events, [])

    def test_ambiguous_cues_never_confirm(self):
        for cues, reason in (
            (STIRRING, "moving"),
            (ASLEEP | {"moving": None}, "motion_unknown"),
            (FACE_HIDDEN, "eyes_unknown"),
            (ASLEEP | {"present": None, "eyes": "unknown"}, "not_visible"),
            (ASLEEP | {"present": None}, "conflict"),
            (EMPTY | {"eyes": "open"}, "conflict"),
        ):
            with self.subTest(reason=reason, cues=cues):
                result = Feed().run(cues, 300)
                self.assertEqual(
                    (result.state, result.reason, result.candidate, result.evidence_s),
                    ("unknown", reason, None, 0.0),
                )

    # Pickup

    def test_pickup_is_not_a_wake(self):
        self.napping()
        self.feed.run(AWAKE | {"moving": True}, 10)
        leaving = self.feed.run(EMPTY, 10)
        self.assertEqual(
            (leaving.state, leaving.reason), ("unknown", "confirming_empty")
        )
        self.assertEqual(self.feed.run(EMPTY, 1).state, "empty")
        self.assertEqual(self.feed.run(AWAKE, 31).state, "possible_awake")
        self.assertEqual(self.feed.events, [])

    def test_brief_absence_retires_an_occupied_baseline(self):
        for name, before, after, state in (
            ("nap then awake", ASLEEP, AWAKE, "possible_awake"),
            ("awake then nap", AWAKE, ASLEEP, "possible_nap"),
        ):
            for absent in (1, 10):
                with self.subTest(name, absent=absent):
                    feed = Feed()
                    feed.run(before, 121)
                    gone = feed.run(EMPTY, absent)
                    self.assertEqual((gone.state, gone.since), ("unknown", None))
                    returned = feed.run(after, 1)
                    self.assertEqual(
                        (returned.state, returned.since), ("unknown", None)
                    )
                    self.assertEqual(feed.run(after, 120).state, state)
                    self.assertEqual(feed.events, [])

    # Lost visibility

    def test_short_loss_is_unknown_and_restarts_evidence(self):
        for cues in (FACE_HIDDEN,):
            with self.subTest(cues=cues):
                self.feed = Feed()
                self.napping()
                self.feed.run(AWAKE, 20)
                lost = self.feed.run(cues, 20)
                self.assertEqual((lost.state, lost.since), ("unknown", None))
                self.feed.run(AWAKE, 30)
                self.assertEqual(self.feed.events, [])
                self.assertEqual(self.feed.run(AWAKE, 1).event, "wake")

    def test_prolonged_loss_resets_the_baseline(self):
        for samples, events in ((29, ["wake"]), (30, [])):
            for cues in (FACE_HIDDEN,):
                with self.subTest(samples=samples, cues=cues):
                    self.feed = Feed()
                    self.napping()
                    self.feed.run(cues, samples)
                    self.assertEqual(self.feed.run(AWAKE, 31).state, "possible_awake")
                    self.assertEqual(self.feed.events, events)

    def test_bad_quality_never_confirms_even_with_clear_cues(self):
        for quality in ("gap", "blocked", "scene_change", "frozen", "stale"):
            with self.subTest(quality):
                result = Feed().run(ASLEEP | {"quality": quality}, 300)
                self.assertEqual((result.state, result.reason), ("unknown", quality))

    # Discontinuities

    def test_loss_of_source_continuity_resets_at_once(self):
        for quality in ("gap", "scene_change", "stale", "frozen"):
            with self.subTest(quality):
                self.feed = Feed()
                self.napping()
                self.feed.run(AWAKE | {"quality": quality}, 1)
                self.assertEqual(self.feed.run(AWAKE, 31).state, "possible_awake")
                self.assertEqual(self.feed.events, [])

    def test_failure_report_with_last_sequence_breaks_continuity(self):
        for quality in ("frozen", "stale", "gap", "scene_change"):
            with self.subTest(quality=quality):
                self.feed = Feed()
                self.napping()
                self.feed.run(AWAKE, 30)
                self.feed.send(AWAKE, quality=quality)
                self.feed.run(AWAKE, 31)
                self.assertEqual(self.feed.events, [])

    def test_old_failure_report_does_not_reset_a_new_source(self):
        self.feed.epoch = 1
        self.napping()
        self.feed.run(AWAKE, 30)
        self.feed.send(AWAKE, quality="frozen", epoch=0)
        self.assertEqual(self.feed.run(AWAKE, 1).event, "wake")

    def test_unverified_occupancy_breaks_continuity(self):
        for sample in (BLOCKED, {"present": None, "eyes": "unknown", "moving": None}):
            self.feed = Feed()
            self.napping()
            self.feed.run(sample, 1)
            self.feed.run(AWAKE, 31)
            self.assertEqual(self.feed.events, [])

    def test_time_jump_and_source_restart_reset(self):
        for name, seconds, epoch, seq in (
            ("missing samples", 3.1, 0, 1),
            ("clock went back", -1.0, 0, 1),
            ("restart", 1.0, 1, -121),
        ):
            with self.subTest(name):
                self.feed = Feed()
                self.napping()
                self.feed.at += seconds
                self.feed.epoch += epoch
                self.feed.seq += seq
                result = self.feed.send(AWAKE)
                self.assertEqual(
                    (result.state, result.reason, result.evidence_s),
                    ("unknown", "discontinuity", 0.0),
                )
                self.assertEqual(self.feed.run(AWAKE, 30).state, "possible_awake")
                self.assertEqual(self.feed.events, [])

    def test_manual_reset_accepts_a_new_sequence_silently(self):
        self.napping()
        self.feed.detector.reset()
        self.feed.at = self.feed.seq = 0
        self.assertEqual(self.feed.run(AWAKE, 31).state, "possible_awake")
        self.assertEqual(self.feed.events, [])

    # Coverage and input checks

    def test_persistently_sparse_samples_never_confirm(self):
        for cues in (ASLEEP, AWAKE, EMPTY):
            for step in (1.3, 2, 3):
                with self.subTest(cues=cues, step=step):
                    result = Feed().run(cues, 2000, step=step)
                    self.assertEqual(
                        (result.state, result.reason), ("unknown", "sparse")
                    )

    def test_repeated_times_and_bursts_cannot_pad_sparse_coverage(self):
        for name, steps in (
            ("only repeated times", [0]),
            ("repeated times", [2, 0, 0, 0]),
            ("bursts", [2.8, 0.05, 0.05, 0.05, 0.05]),
        ):
            with self.subTest(name):
                feed = Feed()
                for _ in range(500):
                    for step in steps:
                        self.assertEqual(feed.run(ASLEEP, 1, step).state, "unknown")
        # A long initial burst must not bank credit for later sparse samples.
        feed = Feed()
        feed.run(ASLEEP, 1000, step=0.01)
        self.assertEqual(feed.run(ASLEEP, 500, step=2).reason, "sparse")

    def test_normal_jitter_confirms_on_time(self):
        for steps in ([0.8, 1.2], [0.95, 1.05], [1, 1, 1, 0.5, 1.5]):
            with self.subTest(steps):
                feed = Feed()
                start = feed.at
                while feed.at - start < 125:
                    for step in steps:
                        result = feed.run(ASLEEP, 1, step)
                self.assertEqual(result.state, "possible_nap")

    def test_sparse_contradiction_withdraws_a_nap_without_a_wake(self):
        self.napping()
        result = self.feed.run(AWAKE, 100, step=2)
        self.assertEqual(
            (result.state, result.reason, result.candidate, result.since),
            ("unknown", "sparse", "possible_awake", None),
        )
        self.assertEqual(self.feed.events, [])

    def test_sparse_contradiction_cannot_resurrect_a_withdrawn_baseline(self):
        for baseline, other in [(ASLEEP, AWAKE), (AWAKE, ASLEEP), (EMPTY, ASLEEP)]:
            with self.subTest(baseline=baseline):
                feed = Feed()
                feed.run(baseline, 121)
                self.assertEqual(feed.run(other, 100, step=2).reason, "sparse")
                restored = feed.run(baseline, 1)
                self.assertEqual((restored.state, restored.since), ("unknown", None))
                feed.run(other, 121)
                self.assertEqual(feed.events, [])

    def test_sparse_recovery_with_the_same_candidate_stays_silent(self):
        self.napping()
        self.feed.run(AWAKE, 21, step=2.0)
        self.assertEqual(self.feed.run(AWAKE, 100).state, "possible_awake")
        self.assertEqual(self.feed.events, [])

    def test_one_missed_sample_is_tolerated(self):
        self.feed.run(ASLEEP, 60)
        self.feed.seq += 1
        self.feed.at += 1
        self.assertEqual(self.feed.run(ASLEEP, 60).state, "possible_nap")

    def test_duplicates_and_old_epochs_cannot_advance(self):
        self.feed.epoch = 1
        self.feed.run(ASLEEP, 120)
        for later in range(1, 200):
            for changes in ({}, {"epoch": 0, "seq": 9999}):
                result = self.feed.send(ASLEEP, at=self.feed.at + later, **changes)
                self.assertEqual(
                    (result.state, result.reason), ("unknown", "out_of_order")
                )
        self.assertEqual(self.feed.run(ASLEEP, 1).evidence_s, 120.0)

    def test_malformed_input_raises_without_changing_state(self):
        self.feed.run(ASLEEP, 120)
        self.feed.at += 1
        self.feed.seq += 1
        for changes in (
            {"at": math.nan},
            {"at": math.inf},
            {"at": -1.0},
            {"at": True},
            {"at": "1"},
            {"epoch": True},
            {"epoch": -1},
            {"seq": 1.0},
            {"quality": "good"},
            {"eyes": None},
            {"present": 1},
            {"moving": "no"},
        ):
            with self.subTest(changes), self.assertRaises(ValueError):
                self.feed.send(ASLEEP, **changes)
        self.assertEqual(self.feed.send(ASLEEP).state, "possible_nap")

    def test_estimate_is_immutable(self):
        result = self.feed.run(ASLEEP, 1)
        with self.assertRaises(FrozenInstanceError):
            result.state = "possible_nap"


if __name__ == "__main__":
    unittest.main()
