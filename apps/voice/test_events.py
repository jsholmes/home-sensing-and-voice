import ast
import inspect
import subprocess
import sys
import unittest
from pathlib import Path

import events
from events import Decision, Event, Level, Preview, Topic, demo


class Events(unittest.TestCase):
    def setUp(self) -> None:
        self.review = Preview(dry_run=True)
        self.normal = Event(1, Topic.DEMO_LINK, Level.NORMAL, 0)

    def test_default_off_even_for_urgent(self) -> None:
        disabled = Preview()
        urgent = Event(1, Topic.DEMO_LINK, Level.URGENT, 0)
        self.assertEqual(disabled.evaluate(urgent, 0, 720), Decision.DISABLED)
        self.assertEqual(disabled.acknowledge(1, 0), Decision.DISABLED)
        self.assertFalse(disabled.history)
        with self.assertRaises(TypeError):
            Preview(dry_run="no")  # type: ignore[arg-type]

    def test_local_quiet_hours_cross_midnight(self) -> None:
        for minute in (22 * 60, 23 * 60 + 59, 0, 6 * 60 + 59):
            self.assertEqual(
                Preview(dry_run=True).evaluate(self.normal, 0, minute), Decision.QUIET
            )
        for minute in (7 * 60, 21 * 60 + 59):
            self.assertEqual(
                Preview(dry_run=True).evaluate(self.normal, 0, minute), Decision.REVIEW
            )

    def test_suppression_and_one_escalation_without_any_delivery(self) -> None:
        self.assertEqual(self.review.evaluate(self.normal, 0, 0), Decision.QUIET)
        self.assertEqual(self.review.evaluate(self.normal, 1, 1), Decision.DUPLICATE)
        urgent = Event(1, Topic.DEMO_LINK, Level.URGENT, 0)
        self.assertEqual(self.review.evaluate(urgent, 2, 2), Decision.PRIORITY)
        self.assertEqual(self.review.evaluate(urgent, 3, 3), Decision.DUPLICATE)
        self.assertEqual(self.review.evaluate(self.normal, 4, 4), Decision.DUPLICATE)

    def test_acknowledgement_is_scoped_terminal_and_never_extends_expiry(self) -> None:
        self.assertEqual(self.review.acknowledge(1, 1), Decision.UNKNOWN)
        self.assertEqual(self.review.evaluate(self.normal, 2, 700), Decision.REVIEW)
        self.assertEqual(self.review.acknowledge(1, 3), Decision.ACK)
        self.assertEqual(self.review.acknowledge(1, 4), Decision.ACKNOWLEDGED)
        self.assertEqual(
            self.review.evaluate(Event(1, Topic.DEMO_LINK, Level.URGENT, 0), 5, 701),
            Decision.ACKNOWLEDGED,
        )
        self.assertEqual(
            self.review.evaluate(Event(2, Topic.DEMO_LINK, Level.INFO, 4), 6, 701),
            Decision.DIGEST,
        )
        self.assertEqual(self.review.evaluate(self.normal, 900, 715), Decision.EXPIRED)
        self.assertEqual(self.review.acknowledge(1, 901), Decision.EXPIRED)

    def test_conflict_invalid_and_backwards_inputs(self) -> None:
        self.review.evaluate(self.normal, 5, 0)
        for change in (
            Event(1, Topic.DEMO_JOB, Level.NORMAL, 0),
            Event(1, Topic.DEMO_LINK, Level.NORMAL, 1),
        ):
            self.assertEqual(self.review.evaluate(change, 6, 0), Decision.CONFLICT)
        self.assertEqual(
            self.review.evaluate(Event(3, Topic.DEMO_JOB, Level.NORMAL, 12), 7, 0),
            Decision.FUTURE,
        )
        with self.assertRaises(ValueError):
            self.review.evaluate(self.normal, 6, 1)
        with self.assertRaises(ValueError):
            self.review.evaluate(self.normal, 8, 1440)
        with self.assertRaises(ValueError):
            Event(1, "arbitrary", Level.INFO, 1)  # type: ignore[arg-type]

    def test_fixed_replay_is_stable_and_has_no_output_adapter(self) -> None:
        self.assertEqual(demo(), demo())
        self.assertIn("disabled", demo())
        self.assertIn("would_prioritize", demo())
        tree = ast.parse(inspect.getsource(events))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertIn(node.module, {"enum", "dataclasses"})
            self.assertNotIsInstance(node, ast.Import)
        self.assertEqual(list(inspect.signature(Preview).parameters), ["dry_run"])

    def test_replay_runs_with_io_and_process_launch_forbidden(self) -> None:
        script = """
import sys
import events
def deny(name, args):
    if name in ('open','import','subprocess.Popen','ctypes.dlopen') or name.startswith(('socket.', 'os.')):
        raise RuntimeError(name)
sys.addaudithook(deny)
assert events.demo()
"""
        subprocess.run(
            [sys.executable, "-B", "-c", script],
            cwd=Path(__file__).parent,
            check=True,
            timeout=5,
        )
