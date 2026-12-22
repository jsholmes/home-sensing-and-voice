import json
import unittest
from datetime import timedelta
from pathlib import Path

from pydantic import ValidationError

from apps.sensing.replay import at, context, fixture, replay
from contracts.v1.sensing import SCHEMA, Diary


class ReplayTest(unittest.TestCase):
    def test_consistent_transfer_keeps_conditional_bounds(self) -> None:
        events = fixture()
        result = replay(events, at("10:35:00"))
        self.assertEqual(result.state, "likely_asleep")
        self.assertEqual(result.onset_earliest, at("10:02:00"))
        self.assertEqual(result.onset_latest, at("10:05:00"))
        self.assertEqual(result.continuity, "inferred")
        self.assertEqual(
            [(g.start, g.end) for g in result.gaps], [(at("10:11:00"), at("10:12:00"))]
        )
        self.assertEqual(result.last_observed, at("10:34:58"))
        self.assertEqual(result.expires_at, at("10:35:08"))
        self.assertEqual(replay([*reversed(events), *events], at("10:35:00")), result)

    def test_observed_awake_missing_and_unconfirmed_are_distinct(self) -> None:
        events = fixture()
        self.assertEqual(replay(events, at("10:00:00")).state, "awake")
        for stamp in ("09:59:00", "10:04:00", "10:11:30", "10:12:15", "10:39:00"):
            self.assertEqual(replay(events, at(stamp)).state, "unknown", stamp)
        self.assertEqual(replay(events, at("10:47:00")).state, "awake")
        self.assertEqual(replay([], at("10:00:00")).last_observed, None)

    def test_unmatched_track_or_missing_evidence_cannot_bridge(self) -> None:
        events = fixture()
        for bad in ("awake", "empty", "ambiguous", "outage"):
            altered = [
                e.model_copy(update={"kind": bad}) if e.kind == "matched" else e
                for e in events
            ]
            self.assertNotEqual(
                replay(altered, at("10:35:00")).onset_earliest, at("10:02:00"), bad
            )
        partial = [e for e in events if e.at < at("10:06:00") or e.at > at("10:10:00")]
        self.assertNotEqual(
            replay(partial, at("10:35:00")).onset_earliest, at("10:02:00")
        )

    def test_restart_breaks_continuity_until_new_onset(self) -> None:
        events = [
            e.model_copy(update={"session": "s2"}) if e.at >= at("10:20:00") else e
            for e in fixture()
        ]
        result = replay(events, at("10:35:00"))
        self.assertIsNone(result.onset_earliest)
        self.assertEqual(result.state, "unknown")

    def test_no_search_into_future_or_delayed_packets(self) -> None:
        events = fixture()
        earlier = [e for e in events if e.at <= at("10:05:00")]
        delayed = earlier[-1].model_copy(update={"received": at("10:05:02")})
        self.assertEqual(
            replay([*earlier[:-1], delayed], at("10:05:01")).state, "unknown"
        )
        self.assertEqual(replay(earlier, at("10:05:10")).state, "unknown")
        with self.assertRaises(ValueError):
            replay([*earlier, delayed], at("10:05:02"))

    def test_occupancy_is_separate_and_expires(self) -> None:
        events = fixture()
        self.assertEqual(context(events, "a", at("10:04:00")).occupancy, "occupied")
        self.assertEqual(context(events, "a", at("10:35:00")).occupancy, "unknown")
        self.assertEqual(context(events, "b", at("10:35:00")).occupancy, "occupied")
        self.assertEqual(context(events, "b", at("10:39:00")).occupancy, "unknown")
        empty = events[0].model_copy(update={"kind": "empty"})
        self.assertEqual(context([empty], "a", empty.at).occupancy, "empty")
        self.assertEqual(replay([empty], empty.at).state, "unknown")

    def test_schema_matches_and_rejects_fabricated_precision(self) -> None:
        path = Path(__file__).resolve().parents[2] / "contracts/v1/sensing.schema.json"
        self.assertEqual(json.loads(path.read_text()), SCHEMA.json_schema())
        good = replay(fixture(), at("10:35:00"))
        self.assertEqual(
            SCHEMA.validate_json(good.model_dump_json(by_alias=True)), good
        )
        with self.assertRaises(ValidationError):
            Diary.model_validate_json(
                good.model_dump_json(by_alias=True, exclude={"type"})
            )
        for changes in (
            {"state": "awake"},
            {"last_observed": good.as_of + timedelta(seconds=1)},
            {"onset_latest": None},
            {"confidence": 0.99},
            {"continuity": "observed"},
            {"private_text": "x"},
            {"schema": 2},
        ):
            with self.assertRaises(ValidationError):
                Diary.model_validate({**good.model_dump(by_alias=True), **changes})
