import io
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace

from apps.sensing.doorway import (
    ARMS,
    EPISODES,
    QUIET,
    Crossing,
    Episode,
    Rules,
    Score,
    Stream,
    activations,
    brief,
    gaps,
    main,
    pulses,
    report,
    score,
)

ENTRY = Crossing(20, 21, "entry")
SEEN = pulses((20, 26))
DEFAULT_RULES = Rules()


def radar(
    stream: Stream,
    *crossings: Crossing,
    camera: Stream = SEEN,
    rules: Rules = DEFAULT_RULES,
) -> Score:
    return score(
        Episode("t", camera, stream, QUIET, crossings), "camera + radar", rules
    )


class DoorwayTest(unittest.TestCase):
    def test_only_an_observed_off_to_on_change_is_an_activation(self) -> None:
        cases: list[tuple[Stream, list[int]]] = [
            (((0, "off"), (5, "on")), [5]),
            (((0, "on"), (5, "on")), []),  # Held before the recording
            (((0, "off"), (5, "on"), (9, "on")), [5]),  # Repeated report
            (((0, "off"), (5, "unavailable"), (9, "on")), []),  # Reconnected on
            (((0, "off"), (5, "unavailable"), (9, "off"), (10, "on")), [10]),
            ((), []),
        ]
        for stream, expected in cases:
            self.assertEqual(activations(stream), expected, stream)

    def test_reconnect_is_lost_coverage_but_a_held_sensor_is_a_miss(self) -> None:
        reconnect: Stream = ((0, "off"), (10, "unavailable"), (21, "on"))
        self.assertEqual(radar(reconnect, ENTRY).outcomes, ("lost",))
        held = radar(((0, "off"), (2, "on")), ENTRY)
        self.assertEqual((held.outcomes, held.uncorroborated), (("missed",), 1))

    def test_pair_window_is_inclusive_in_both_directions(self) -> None:
        for at, expected in (
            (14, "missed"),
            (15, "found"),
            (25, "found"),
            (26, "missed"),
        ):
            self.assertEqual(radar(pulses((at, 40)), ENTRY).outcomes, (expected,), at)
        wide = radar(pulses((26, 40)), ENTRY, rules=Rules(pair_s=6))
        self.assertEqual(wide.outcomes, ("found",))

    def test_review_window_is_inclusive(self) -> None:
        for bounds, expected in (
            ((16, 17), "found"), ((15, 16), "missed"),
            ((23, 24), "found"), ((24, 25), "missed"),
        ):  # fmt: skip
            result = radar(pulses((22, 25)), Crossing(*bounds, "exit"))
            self.assertEqual(result.outcomes, (expected,), bounds)
            self.assertEqual(result.false, int(expected == "missed"), bounds)

    def test_outage_matters_only_when_it_touches_the_evidence_window(self) -> None:
        # Pair window is 15..25. Recovery at 15 cannot show a change at 15.
        for start, stop, expected in (
            (5, 14, "missed"), (5, 15, "lost"), (25, 30, "lost"), (26, 30, "missed"),
        ):  # fmt: skip
            stream: Stream = ((0, "off"), (start, "unavailable"), (stop, "off"))
            self.assertEqual(radar(stream, ENTRY).outcomes, (expected,), (start, stop))
        never = radar((), ENTRY)
        self.assertEqual((never.outcomes, never.blind_s), (("lost",), 60))

    def test_missing_recording_at_the_edges_is_not_a_miss(self) -> None:
        for bounds in ((1, 2), (59, 60)):
            ep = Episode("t", QUIET, QUIET, QUIET, (Crossing(*bounds, "entry"),))
            self.assertEqual(score(ep, "camera only").outcomes, ("lost",), bounds)

    def test_radar_outage_cannot_excuse_a_healthy_camera_miss(self) -> None:
        self.assertEqual(radar((), ENTRY, camera=QUIET).outcomes, ("missed",))

    def test_camera_outage_is_lost_even_if_the_sensor_fires(self) -> None:
        camera: Stream = ((0, "off"), (15, "unavailable"), (22, "on"))
        self.assertEqual(radar(SEEN, ENTRY, camera=camera).outcomes, ("lost",))

    def test_passerby_during_outage_stays_unresolved(self) -> None:
        result = radar(((0, "off"), (15, "unavailable")))
        self.assertEqual((result.lost, result.false, result.uncorroborated), (1, 0, 0))

    def test_aligned_motion_does_not_make_a_passerby_a_crossing(self) -> None:
        self.assertEqual(radar(QUIET).false, 0)
        self.assertEqual(radar(pulses((22, 25))).false, 1)

    def test_one_claim_cannot_count_two_people(self) -> None:
        result = radar(pulses((21, 25)), ENTRY, Crossing(21, 22, "exit"))
        self.assertEqual(result.outcomes, ("ambiguous", "ambiguous"))
        self.assertEqual((result.ambiguous, result.false), (1, 0))

    def test_one_sensor_activation_cannot_corroborate_two_people(self) -> None:
        camera, later = pulses((20, 22), (26, 30)), Crossing(26, 27, "entry")
        merged = radar(pulses((23, 30)), ENTRY, later, camera=camera)
        self.assertEqual(merged.outcomes, ("ambiguous", "ambiguous"))
        separate = radar(pulses((19, 21), (28, 30)), ENTRY, later, camera=camera)
        self.assertEqual(separate.outcomes, ("found", "found"))
        # A shared activation must not vouch for a passerby either.
        self.assertEqual(radar(pulses((23, 30)), camera=camera).false, 0)

    def test_repeat_claims_for_one_crossing_are_false_matches(self) -> None:
        ep = Episode("t", pulses((18, 19), (20, 21), (22, 23)), QUIET, QUIET, (ENTRY,))
        result = score(ep, "camera only")
        self.assertEqual((result.outcomes, result.false), (("found",), 2))

    def test_overlapping_windows_do_not_hide_duplicate_claims(self) -> None:
        camera = pulses((10, 11), (20, 21), (30, 31))
        reviews = (
            Crossing(10, 30, "entry"),
            Crossing(30, 30, "entry"),
            Crossing(30, 30, "exit"),
        )
        result = score(Episode("t", camera, QUIET, QUIET, reviews), "camera only")
        self.assertEqual((result.false, result.ambiguous), (1, 2))

    def test_outage_at_final_second_is_lost(self) -> None:
        camera: Stream = ((0, "off"), (60, "unavailable"))
        ep = Episode("t", camera, QUIET, QUIET, (Crossing(57, 57, "exit"),))
        self.assertEqual(score(ep, "camera only").outcomes, ("lost",))

    def test_arms_differ_only_by_their_own_sensor(self) -> None:
        for ep in EPISODES:
            blank = replace(ep, radar=(), csi=())
            self.assertEqual(score(ep, "camera only"), score(blank, "camera only"))
            swapped = replace(ep, radar=ep.csi, csi=ep.radar)
            self.assertEqual(
                score(ep, "camera + radar"), score(swapped, "camera + CSI")
            )

    def test_moving_evidence_changes_the_score_and_review_does_not_change_claims(
        self,
    ) -> None:
        for ep in EPISODES:
            for arm in ARMS:
                real, unlabelled = score(ep, arm), score(replace(ep, crossings=()), arm)
                claimed = real.activations - real.lost - real.uncorroborated
                kept = unlabelled.false + unlabelled.ambiguous
                self.assertEqual(claimed, kept, (ep.name, arm))
        self.assertEqual(radar(pulses((22, 25)), ENTRY).outcomes, ("found",))
        self.assertEqual(radar(pulses((40, 45)), ENTRY).outcomes, ("missed",))

    def test_every_activation_has_one_fate(self) -> None:
        for ep in EPISODES:
            for arm in ARMS:
                for rules in (Rules(), Rules(0, 0), Rules(60, 60)):
                    s = score(ep, arm, rules)
                    self.assertEqual(len(s.outcomes), len(ep.crossings))
                    fates = s.false + s.ambiguous + s.lost + s.uncorroborated
                    self.assertEqual(s.outcomes.count("found") + fates, s.activations)

    def test_show_unresolved_proposals_alongside_lost_crossings(self) -> None:
        stream: Stream = ((0, "off"), (6, "unavailable"), (20, "off"), (33, "on"))
        camera = pulses((10, 11), (30, 31), (36, 37))
        result = radar(stream, Crossing(10, 10, "entry"), camera=camera)
        self.assertEqual(brief(result), "1 lost, 3 unresolved proposals")

    def test_fixture_totals(self) -> None:
        # found, missed, ambiguous, lost, false. Worked out by hand from the episodes.
        expected = {
            "camera only": (7, 1, 2, 1, 3),
            "camera + radar": (6, 2, 2, 1, 1),
            "camera + CSI": (3, 2, 4, 2, 1),
        }
        for arm in ARMS:
            rows = [score(ep, arm) for ep in EPISODES]
            n = Counter(o for s in rows for o in s.outcomes)
            total = (n["found"], n["missed"], n["ambiguous"], n["lost"])
            self.assertEqual((*total, sum(s.false for s in rows)), expected[arm], arm)

    def test_blind_time_is_a_union(self) -> None:
        ep = Episode("t", ((0, "off"), (10, "unavailable"), (20, "off")),
                     ((5, "off"), (15, "unavailable"), (30, "off")), QUIET)  # fmt: skip
        self.assertEqual(gaps(ep.radar, 60), [(0, 5), (15, 30)])
        self.assertEqual(score(ep, "camera only").blind_s, 10)
        self.assertEqual(score(ep, "camera + radar").blind_s, 25)

    def test_malformed_input_is_rejected(self) -> None:
        bad: list[object] = [
            ((5, "off"), (5, "on")), ((9, "off"), (5, "on")), ((61, "on"),),
            ((-1, "off"),), ((float("nan"), "off"),), ((True, "off"),), ((0, "quiet"),),
        ]  # fmt: skip
        for stream in bad:
            with self.assertRaises(ValueError, msg=stream):
                Episode("t", QUIET, stream, QUIET)  # type: ignore[arg-type]
        for bounds in ((21, 20), (-1, 3), (59, 61)):
            with self.assertRaises(ValueError, msg=bounds):
                Episode("t", QUIET, QUIET, QUIET, (Crossing(*bounds, "entry"),))
        with self.assertRaises(ValueError):
            Rules(pair_s=-1)

    def test_report_is_repeatable_and_makes_no_vacancy_claim(self) -> None:
        self.assertEqual(report(), report())
        self.assertIn("not evidence of sensor accuracy", report())
        self.assertNotIn("vacant", report().lower())
        self.assertIn("0 reviewed crossings", report([]))

    def test_command_line(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            main([])
        self.assertEqual(out.getvalue(), report() + "\n")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(["--pair-s", "-1"])


if __name__ == "__main__":
    unittest.main()
