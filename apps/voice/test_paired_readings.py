"""Synthetic local files, no site storage, audio or model."""

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import live
from live_session import paired_snapshot

sys.path.insert(
    0, str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
)
from room_readings import read_rooms, snapshot


class SlowReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_sends_no_readings(self):
        async def stalled(*_):
            await asyncio.Event().wait()

        self.assertEqual(await asyncio.wait_for(snapshot(stalled, {}), 1), {})

    async def test_cancellation_propagates(self):
        async def interrupted(*_):
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await snapshot(interrupted, {})


class ReadingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "samples"
        self.folder.mkdir()
        self.policy = {"folder": "samples", "files": {"Room A": "a", "Room B": "b"}}
        self.record = {"t": int(time.time()), "connected": True, "v": 71}
        self.save("a", self.record | {"private": "never copied"})
        self.save("b", self.record | {"v": 68})

    def save(self, slug, obj):
        (self.folder / (slug + ".json")).write_text(json.dumps(obj))

    def read(self):
        return read_rooms(self.root, self.policy)

    def test_read_projects_only_approved_current_numbers(self):
        self.save("unknown", self.record)
        self.assertEqual(
            self.read(), {"Room A": self.record, "Room B": self.record | {"v": 68}}
        )
        for change in (
            {"t": 0},
            {"t": time.time() + 3600},
            {"v": True},
            {"v": float("nan")},
            {"connected": False},
            {"connected": 1},
            {"v": 0},
            {"v": "open"},
        ):
            self.save("b", self.record | change)
            self.assertEqual(self.read(), {"Room A": self.record})
        self.save("b", {"t": self.record["t"], "v": 71})
        self.assertEqual(self.read(), {"Room A": self.record})

    def test_no_traversal_links_pipes_or_unbounded_input(self):
        path = self.folder / "b.json"
        for raw in (
            b'{"t":',
            b"[" * 1890,
            b" " * 4100 + json.dumps(self.record).encode(),
            b"\xff",
        ):
            path.write_bytes(raw)
            self.assertEqual(self.read(), {"Room A": self.record})
        path.unlink()
        path.symlink_to(self.folder / "a.json")
        self.assertEqual(self.read(), {"Room A": self.record})
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(self.read(), {"Room A": self.record})
        self.policy["files"]["Room B"] = "../samples/a"
        self.assertNotIn("Room B", self.read())
        (self.root / "alias").symlink_to(self.folder)
        for folder in ("alias", "../samples", "/etc", "missing", None):
            self.policy["folder"] = folder
            self.assertEqual(self.read(), {})
        for policy in (None, 42, {}, {"folder": "samples", "files": ["a"]}):
            self.assertEqual(read_rooms(self.root, policy), {})

    def test_bridge_revalidates_and_never_merges(self):
        result = paired_snapshot(self.read(), ("Room A",))
        self.assertEqual(result, {"Room A": self.record})
        for x in (
            None,
            {},
            [],
            {"Room A": self.record | {"connected": False}},
            {"Room A": self.record | {"units": "C"}},
            {"Room A": self.record | {"t": 0}},
            {"Room A": []},
            {"room a": self.record},
        ):
            self.assertEqual(paired_snapshot(x, ("Room A",)), {})
        self.assertEqual(
            paired_snapshot({"Room A": self.record | {"raw": "omit"}}, ("Room A",)),
            result,
        )
        with self.assertRaisesRegex(ValueError, "paired TLS"):
            live.LiveBridge(
                {
                    "device": "one",
                    "satellite": "two",
                    "ha": "127.0.0.1",
                    "context_rooms": ["Room A"],
                    "paired_room_readings": True,
                },
                "fake",
            )
