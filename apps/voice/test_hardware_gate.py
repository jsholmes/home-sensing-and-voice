"""Invented labels exercise validation only. No hardware performance is asserted."""

import unittest

from hardware_gate import compare
from test_benchmark import event, outcome, run, text, turn
from voice_trace import Trace, TraceError, parse


def sample(
    satellite: str = "stock", *, failure: bool = False, **overrides: str
) -> Trace:
    header = run(evidence="physical")
    header["versions"].update(satellite=satellite, **overrides)
    return parse(
        text(
            header,
            turn(),
            event("request_end", 100),
            *(
                [outcome("failed", reason="timeout")]
                if failure
                else [event("answer_start", 550), outcome()]
            ),
        )
    )


class HardwareGate(unittest.TestCase):
    def test_rejects_invented_or_server_only_measurements_on_either_side(self) -> None:
        for fixture in (
            run(),
            run(
                evidence="loopback",
                clocks={"bridge": {"layer": "server", "uncertainty_ms": 1}},
            ),
        ):
            fake = parse(text(fixture, turn(), outcome()))
            for pair in ((sample(), fake), (fake, sample())):
                with self.assertRaisesRegex(TraceError, "physical"):
                    compare(*pair)

    def test_requires_an_endpoint_change_and_fixed_backend(self) -> None:
        with self.assertRaisesRegex(TraceError, "endpoint"):
            compare(sample(), sample())
        for field in ("bridge", "model", "provider"):
            with self.assertRaisesRegex(TraceError, "backend"):
                compare(sample(), sample("candidate", **{field: "different"}))
        self.assertIn("different", compare(sample(), sample(firmware="different")))

    def test_preserves_the_same_turn_plan_and_exposure(self) -> None:
        for change in ({"turn": "t02"}, {"start": "cold"}, {"expects": ["action"]}):
            other = sample("candidate")
            item = other.attempts[0]
            item.turn = item.turn.model_copy(update=change)
            with self.assertRaisesRegex(TraceError, "turn plan"):
                compare(sample(), other)
        other = sample("candidate")
        other.run = other.run.model_copy(update={"listen_hours": 1})
        with self.assertRaisesRegex(TraceError, "listening"):
            compare(sample(), other)

    def test_missing_sound_counts_even_if_the_faster_device_did_not_reply(self) -> None:
        report = compare(sample(), sample("candidate", failure=True))
        self.assertIn("450.0", report)
        self.assertIn("Silent failures | 0/1 | 1/1", report)
        self.assertIn("Not exercised", report)
        self.assertIn("unmeasured", report.lower())
        self.assertIn("HOLD", report)
        self.assertNotIn("GO", report)
