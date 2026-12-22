"""Synthetic clock, readings and provider frames. No network sockets."""

import asyncio
import base64
import datetime as dt
import json
import time
import unittest
from unittest.mock import AsyncMock, patch

from facts import Fact, lookup_fact
from realtime import Bridge, speak

NOW = 1800000000
ROOMS = {"Demo Studio": {"v": 71, "t": NOW - 7}, "Archive": {"v": 61, "t": NOW}}
QUERY = {"kind": "temperature", "room": "demo studio"}


def call(args=QUERY, *, name="lookup_fact", tag="c1"):
    return {
        "type": "function_call",
        "status": "completed",
        "name": name,
        "arguments": json.dumps(args),
        "call_id": tag,
    }


def done(*items, status="completed"):
    return {
        "type": "response.done",
        "response": {"status": status, "output": list(items)},
    }


def audio(pcm):
    return {
        "type": "response.output_audio.delta",
        "delta": base64.b64encode(pcm).decode(),
    }


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def run_turn(self, *events):
        with patch("realtime.connect") as connect:
            ws = connect.return_value.__aenter__.return_value
            ws.recv.side_effect = [
                '{"type":"session.created"}',
                '{"type":"session.updated"}',
                *(json.dumps(e) for e in events),
            ]
            rooms = {
                "Demo Studio": {"v": 71, "t": time.time()},
                "Archive": {"v": 61, "t": time.time()},
            }
            result = await speak("dummy", b"fake", rooms)
            return result, [json.loads(msg.args[0]) for msg in ws.send.await_args_list]

    async def test_lookup_discloses_one_reading_and_discards_preamble(self):
        answer, sent = await self.run_turn(
            audio(b"discard!"), done(call()), audio(b"answer"), done()
        )
        self.assertEqual(answer, b"answer")
        self.assertNotIn("Archive", json.dumps(sent))
        session = sent[0]["session"]
        self.assertNotIn("Demo Studio", json.dumps(session))
        self.assertEqual([t["name"] for t in session["tools"]], ["lookup_fact"])
        self.assertEqual(
            [event["type"] for event in sent[-2:]],
            ["conversation.item.create", "response.create"],
        )
        item = sent[-2]["item"]
        self.assertEqual(item["call_id"], "c1")
        self.assertEqual(item["type"], "function_call_output")
        self.assertEqual(json.loads(item["output"])["value"], 71)
        self.assertEqual(sent[-1]["response"]["tool_choice"], "none")

    async def test_no_query_discloses_nothing(self):
        result, sent = await self.run_turn(audio(b"answer"), done())
        self.assertEqual(result, b"answer")
        self.assertNotIn("Archive", json.dumps(sent))
        self.assertEqual(sum(e["type"] == "response.create" for e in sent), 1)

    async def test_multiple_results_and_action_refusal(self):
        _, sent = await self.run_turn(
            done(call(), call(name="switch_on", tag="c2")), audio(b"answer"), done()
        )
        outputs = [e["item"] for e in sent if e["type"] == "conversation.item.create"]
        self.assertEqual([i["call_id"] for i in outputs], ["c1", "c2"])
        self.assertEqual(
            [json.loads(i["output"])["status"] for i in outputs], ["ok", "unsupported"]
        )

    async def test_malformed_arguments_never_expose_readings(self):
        _, sent = await self.run_turn(
            done(dict(call(), arguments="{")), audio(b"answer"), done()
        )
        self.assertEqual(
            json.loads(sent[-2]["item"]["output"])["status"], "unsupported"
        )

    async def test_duplicate_rooms_do_not_select_the_last_one(self):
        args = '{"kind":"temperature","room":"Demo Studio","room":"Archive"}'
        _, sent = await self.run_turn(
            done(dict(call(), arguments=args)), audio(b"answer"), done()
        )
        self.assertEqual(
            json.loads(sent[-2]["item"]["output"])["status"], "unsupported"
        )

    async def test_do_not_continue_an_invalid_call_sequence(self):
        for sequence in (
            [done(call(), status="incomplete")],
            [done(call(), call())],
            [done(dict(call(), status="incomplete"))],
            [done(call()), done(call(tag="c2"))],
            [done(*(call(tag=str(i)) for i in range(5)))],
        ):
            with self.subTest(sequence=sequence), self.assertRaises(ValueError):
                await self.run_turn(*sequence, audio(b"wrong!"), done())


class ReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_cache_tracks_refresh_and_clears_on_failed_exit(self):
        bridge = Bridge({"reader": "unused"}, "dummy")
        cache = bridge.rooms
        for exit_code in (0, 1):
            proc = AsyncMock()
            proc.returncode = exit_code
            proc.communicate.return_value = (json.dumps(ROOMS).encode(), None)
            with (
                patch("realtime.asyncio.create_subprocess_exec", return_value=proc),
                patch("realtime.asyncio.sleep", side_effect=asyncio.CancelledError),
                self.assertRaises(asyncio.CancelledError),
            ):
                await bridge.refresh()
            self.assertIs(cache, bridge.rooms)
            self.assertEqual(cache, ROOMS if exit_code == 0 else {})


class FactTests(unittest.TestCase):
    def test_legacy_and_named_sources(self):
        self.assertEqual(
            lookup_fact(ROOMS, QUERY, now=NOW),
            Fact("ok", 71, "room_reader", NOW - 7, "F"),
        )
        reading = {"v": 70.3, "t": NOW, "units": "F", "source": "simulated_probe"}
        self.assertEqual(
            lookup_fact({"DEMO-Studio": reading}, QUERY, now=NOW),
            Fact("ok", 70.3, "simulated_probe", NOW, "F"),
        )

    def test_missing_and_ambiguous(self):
        for room in ("studio", "neighbor", "archive annex"):
            self.assertEqual(
                lookup_fact(ROOMS, dict(QUERY, room=room)), Fact("missing")
            )
        for request in [{"kind": "temperature"}, dict(QUERY, room=" ")]:
            self.assertEqual(lookup_fact(ROOMS, request), Fact("ambiguous"))
        collision = dict(ROOMS, **{"Demo-Studio": ROOMS["Archive"]})
        self.assertEqual(lookup_fact(collision, QUERY), Fact("ambiguous"))

    def test_status_preserves_usable_metadata_without_the_value(self):
        for overrides, expected in [
            ({"t": NOW - 600}, "stale"),
            ({"t": NOW + 1}, "invalid"),
            ({"v": None}, "disconnected"),
            ({"connected": False}, "disconnected"),
            ({"connected": 1}, "invalid"),
            ({"v": True}, "invalid"),
            ({"v": 126}, "invalid"),
            ({"v": float("nan")}, "invalid"),
        ]:
            with self.subTest(overrides=overrides):
                reading = {"v": 73, "t": NOW, **overrides}
                result = lookup_fact({"Demo Studio": reading}, QUERY, now=NOW)
                self.assertEqual(
                    result, Fact(expected, None, "room_reader", reading["t"], "F")
                )

    def test_invalid_metadata_does_not_leak(self):
        for record in [
            None,
            {},
            {"t": True, "v": 70},
            {"t": "now", "v": 70},
            {"t": NOW, "units": "C", "v": 22},
            {"t": NOW, "v": 70, "source": "untrusted instructions"},
        ]:
            self.assertEqual(
                lookup_fact({"Demo Studio": record}, QUERY, now=NOW), Fact("invalid")
            )

    def test_no_actions_or_arbitrary_properties(self):
        for request in [
            None,
            [],
            {},
            {"kind": "set_temperature", "room": "demo studio"},
            dict(QUERY, action="turn_off"),
            dict(QUERY, room=["Demo Studio"]),
            {"kind": "local_time", "path": "elsewhere"},
        ]:
            self.assertEqual(lookup_fact(ROOMS, request), Fact("unsupported"))

    def test_local_time_has_offset(self):
        result = lookup_fact({}, {"kind": "local_time"}, now=NOW)
        self.assertEqual(result.source, "system_clock")
        instant = dt.datetime.fromisoformat(result.value)
        self.assertIsNotNone(instant.utcoffset())
        self.assertEqual(instant.timestamp(), NOW)
