"""Fictional paired microphones, room lights and Apple TVs. No device access."""

import asyncio
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from diagnostics import Record
from live import Turn
from live_session import tool_outputs
from live_tools import Tools
from review_turns import call_summary
from test_native_house import House, HouseholdTurn, device
from turn_assessment import evidence
from wyoming.event import Event


ROOM = "Study"
OTHER = "Landing"
ORIGIN = ("mic", "assist_satellite.mic", ROOM)
LIGHT = {"steps": [{"kind": "light", "action": "off", "room": OTHER}]}
TV = {"action": "resume"}
BOTH = {"home_control": LIGHT, "television": {**TV, "room": "here"}}


def proposal(name, args, tag):
    return dict(
        type="function_call",
        call_id=tag,
        name=name,
        status="completed",
        arguments=json.dumps(args),
    )


def batch():
    return [proposal("home_control", LIGHT, "a"), proposal("television", TV, "b")]


class Combined(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.player = NS(state="paused", attributes={"app_name": "Fictional TV"})
        self.remote = NS(state="on", attributes={})
        self.light = replace(
            device("light", "Desk", room=OTHER, state="on", dimmable=True),
            identity="light-a",
        )
        self.points = [self.light]
        self.calls = []
        self.received = []
        self.wire = []
        self.policy = dict(
            room=ROOM,
            apple_tvs={ROOM: "tv-device"},
            lights=True,
            follow_device_area=True,
            playback=True,
            device_id=ORIGIN[0],
            satellite_id=ORIGIN[1],
        )
        self.hass = NS(
            states={"media_player.box": self.player, "remote.box": self.remote},
            services=NS(has_service=lambda *args: True, async_call=self.service),
        )
        self.house = House(self.hass, self.policy, lambda: None)
        self.house.points = lambda only=None: [
            p for p in self.points if only is None or p.eid in only
        ]
        self.ent = self.enterContext(
            patch(
                "fixture_house.television.entities",
                return_value=("media_player.box", "remote.box"),
            )
        )
        self.assist = NS(context=NS(context=None), api=None, get=AsyncMock())
        self.enterContext(
            patch("fixture_house.home_runtime.Assist", return_value=self.assist)
        )
        self.turn = self.new_turn()
        self.t = Turn(1, True, False)
        self.t.paired.set()
        self.t.trace = Record(None, 1, "session", self.t.start, "voice", "asr")
        self.t.trace.data["voice_area"] = ROOM
        self.tools = Tools(None, None, self.t, True, None, native=True, area=ROOM)
        self.tools.combined = True
        self.enterContext(patch("live_tools.async_write_event", self.send))
        self.enterContext(patch("live_tools.async_read_event", self.read))

    def new_turn(self):
        turn = HouseholdTurn(
            self.house, NS(suppress_listening=False), None, lambda: None
        )
        turn.origin = ORIGIN
        return turn

    async def service(self, domain, action, args, **kw):
        self.calls.append((domain, action, args["entity_id"]))
        if domain == "light":
            self.points = [
                replace(p, state="off" if action == "turn_off" else "on")
                for p in self.points
            ]
        if domain == "media_player":
            self.player.state = "playing" if action == "media_play" else "paused"

    async def send(self, event, writer):
        self.wire.append(event.data)

    async def read(self, reader):
        frame = self.wire[-1]
        result = await self.turn.call(frame["name"], frame["args"])
        self.received.append(result)
        return Event(
            type="paired-result",
            data=dict(turn=frame["turn"], seq=frame["seq"], result=result),
        )

    async def run_batch(self, calls=None):
        data = [
            x
            async for x in tool_outputs(
                {}, calls or batch(), self.tools, (), set(), self.t.trace
            )
        ]
        return {x["call_id"]: json.loads(x["output"]) for x in data}

    async def test_programs_keep_parallel_pair_learnable(self):
        self.tools.enable_programs()
        out = await self.run_batch()
        self.assertEqual([r["status"] for r in out.values()], ["ok", "ok"])
        self.assertEqual([item["name"] for item in self.wire], ["combined_control"])
        entries = [c for c in self.t.trace.data["calls"] if c["layer"] == "adapter"]
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(c.get("combined_plan") for c in entries))

    async def lookup_then_pair(self):
        from live_session import generate
        from test_live import Provider

        self.tools.enable_programs(media=True)
        review = AsyncMock(return_value="MATCH")
        self.tools.enable_effect_review(review)
        self.t.trace.input(
            "Continue the show here and switch off the lighting in the Study and Landing.",
            "complete",
            "realtime",
        )
        steps = [dict(kind="light", action="off", room=r) for r in (ROOM, OTHER)]
        peer = Provider()
        peer.done([proposal("home_status", {"topic": "rooms"}, "rooms")])
        peer.done(
            [
                proposal("home_control", {"steps": steps}, "lights"),
                proposal("television", TV, "tv"),
            ]
        )
        peer.delta()
        peer.done()
        await generate(peer, {}, self.t.offer, self.t.mark, tools=self.tools)
        review.assert_awaited_once()
        self.assertEqual(
            [frame["name"] for frame in self.wire], ["home_status", "combined_control"]
        )
        return next(m["response"]["instructions"] for m in peer.sent if "response" in m)

    async def test_media_programs_resolve_rooms_before_one_parallel_pair(self):
        self.points.append(
            replace(device("light", "Shelf", room=ROOM, state="on"), identity="light-b")
        )
        self.hass.services.async_call = self.selective_service
        instructions = await self.lookup_then_pair()
        self.assertCountEqual(self.received[0]["rooms"], [ROOM, OTHER])
        self.assertEqual(self.received[1]["home_control"]["confirmed"], 2)
        self.assertEqual(self.player.state, "playing")
        self.assertIn("exactly these two calls", instructions)
        self.assertIn(
            "separate steps for each requested lighting or shade group", instructions
        )
        self.assertIn("home_status topic rooms without a room filter", instructions)
        self.assertNotIn("For a combined request use ONE room_program", instructions)

    async def test_missing_room_blocks_both_parts_even_after_lookup(self):
        await self.lookup_then_pair()
        self.assertEqual(self.received[0]["rooms"], [OTHER])
        self.assertEqual(self.received[1]["status"], "not_executed")
        self.assertEqual(self.received[1]["reason"], "unknown_room")
        self.assertFalse(self.calls)
        self.assertEqual(self.player.state, "paused")

    async def test_lookup_results_cannot_authorize_legacy_pair(self):
        self.tools.enable_programs()
        self.tools.video_lookups = 1
        out = await self.run_batch()
        self.assertEqual([r["status"] for r in out.values()], ["blocked", "blocked"])
        self.assertFalse(self.wire)

    async def test_three_reads_then_lighting_and_tv(self):
        self.tools.sequence = 3
        out = await self.run_batch()
        self.assertEqual([item["status"] for item in out.values()], ["ok", "ok"])
        self.assertEqual(len(self.wire), 1)
        self.assertEqual(self.wire[0]["seq"], 4)
        self.assertEqual(self.wire[0]["args"], BOTH)
        self.assertEqual(out["a"]["confirmed"], 1)
        self.assertEqual(out["b"]["verified_playback"], "playing")
        self.assertEqual(self.player.state, "playing")
        self.assertNotIn("_binding", json.dumps(out))
        self.assertCountEqual(
            self.calls,
            [
                ("light", "turn_off", [self.light.eid]),
                ("media_player", "media_play", "media_player.box"),
            ],
        )
        self.assertEqual(
            (await self.turn.call("television", dict(action="pause")))["status"],
            "blocked",
        )
        self.assertEqual(
            (await self.tools.invoke("home_control", LIGHT))["status"], "blocked"
        )
        self.assertTrue(self.turn.suppress_listening)
        self.assertFalse(self.house.busy)

    def test_reviewer_knows_why_a_batch_was_rejected(self):
        summary = call_summary(
            dict(
                name="home_control",
                layer="model",
                state="returned",
                arguments=LIGHT,
                result={"status": "one_command_at_a_time"},
            )
        )
        self.assertEqual(summary["status"], "one_command_at_a_time")
        self.assertNotIn(OTHER, json.dumps(summary))

    async def test_parallel_reservations_and_separate_receipts(self):
        started = asyncio.Event()
        entered = set()

        async def joined(domain, action, args, **kw):
            entered.add(domain)
            if len(entered) == 2:
                started.set()
            # The bounds fail this test if we ever serialize the two branches.
            await asyncio.wait_for(started.wait(), 0.45)
            self.assertEqual(
                self.house.busy, {self.light.eid, "media_player.box", "remote.box"}
            )
            with self.assertRaisesRegex(ValueError, "busy"):
                with self.house.reserve((self.light.eid,)):
                    pass
            with self.assertRaisesRegex(ValueError, "busy"):
                with self.house.reserve(("remote.box",)):
                    pass
            await self.service(domain, action, args, **kw)

        self.hass.services.async_call = joined
        out = await self.run_batch(list(reversed(batch())))
        self.assertEqual(list(out), ["b", "a"])
        self.assertTrue(all(v["status"] == "ok" for v in out.values()))
        self.assertEqual(entered, {"light", "media_player"})
        self.assertFalse(self.house.busy)
        report = evidence(self.t.trace.data)
        outcomes = {c["name"]: c for c in report["calls"] if c["layer"] == "adapter"}
        self.assertEqual(outcomes["home_control"]["confirmed"], 1)
        self.assertEqual(outcomes["television"]["action"], "resume")
        self.assertEqual(outcomes["television"]["verified_playback"], "playing")
        self.assertNotIn("Landing", json.dumps(report))

    async def test_partial_failure_no_retry_or_suppression(self):
        async def broken(domain, action, args, **kw):
            if domain == "media_player":
                self.calls.append(("media_player", action, None))
                raise TimeoutError
            await self.service(domain, action, args, **kw)

        self.hass.services.async_call = broken
        results = await self.run_batch()
        self.assertEqual(results["a"]["status"], "ok")
        self.assertEqual(results["b"]["status"], "unconfirmed")
        self.assertNotIn("verified_playback", results["b"])
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.turn.suppress_listening)
        self.assertTrue(self.tools.used and self.turn.used)
        self.assertFalse(self.house.busy)
        self.assertEqual(
            (await self.tools.invoke("television", TV))["status"], "blocked"
        )

    async def test_remote_tv_does_not_close_local_microphone(self):
        self.policy["apple_tvs"] = {"Loft": "xyz"}
        req = [batch()[0], proposal("television", dict(TV, room="Loft"), "b")]
        results = await self.run_batch(req)
        self.assertEqual(results["b"]["status"], "ok")
        self.assertFalse(self.turn.suppress_listening)

    async def test_no_playback_when_already_playing(self):
        self.player.state = "playing"
        results = await self.run_batch()
        self.assertTrue(results["b"]["already"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], "light")

    async def test_preflight_refusal_does_nothing(self):
        self.remote.state = "off"
        results = await self.run_batch()
        self.assertEqual(results["a"], dict(status="not_executed", dispatched=False))
        self.assertEqual(results["b"]["reason"], "unavailable")
        self.assertFalse(self.calls or self.house.busy)
        self.assertFalse(self.turn.suppress_listening)
        self.assertEqual(self.tools.sequence, 1)
        self.assertTrue(self.tools.used and self.turn.used)
        self.assertTrue(
            any(
                c.get("reason") == "unavailable"
                for c in evidence(self.t.trace.data)["calls"]
            )
        )

    async def test_rejected_extra_write_cannot_be_split_into_a_retry(self):
        res = await self.run_batch(
            [*batch(), proposal("timer", {"action": "start", "seconds": 20}, "c")]
        )
        self.assertEqual(
            [v["status"] for v in res.values()], ["one_command_at_a_time"] * 3
        )
        self.assertTrue(self.tools.used)
        self.assertEqual(
            (await self.tools.invoke("television", TV))["status"], "blocked"
        )
        self.assertEqual((await self.run_batch())["a"]["status"], "blocked")
        self.assertFalse(self.wire or self.calls)

    async def test_unsupported_and_malformed_pairs(self):
        for args in (
            dict(action="wake"),
            dict(action="skip_forward"),
            dict(action="resume", app="Stream"),
            dict(action="resume", _expect="x"),
        ):
            self.tools.used = False
            res = await self.run_batch([batch()[0], proposal("television", args, "b")])
            self.assertTrue(
                all(
                    r["status"] in ("one_command_at_a_time", "invalid")
                    for r in res.values()
                )
            )
        self.assertFalse(self.wire)
        for plan in [
            {**BOTH, "approve": True},
            {**BOTH, "television": dict(action="open_app", room=ROOM, app="Stream")},
            {**BOTH, "home_control": dict(**LIGHT, preview=True)},
            {
                **BOTH,
                "home_control": dict(
                    steps=[
                        dict(
                            kind="scene", action="activate", room=OTHER, name="Example"
                        )
                    ]
                ),
            },
            {
                **BOTH,
                "home_control": dict(
                    steps=[dict(kind="light", action="off", room="all")]
                ),
            },
            {
                **BOTH,
                "home_control": dict(
                    steps=[dict(kind="climate", action="off", room=ROOM)]
                ),
            },
            {
                **BOTH,
                "home_control": dict(
                    steps=[dict(kind="light", action="off", room=OTHER, entity_id="*")]
                ),
            },
            {
                **BOTH,
                "home_control": dict(
                    steps=LIGHT["steps"] + [dict(kind="light", action="on", room=OTHER)]
                ),
            },
        ]:
            result = await self.new_turn().call("combined_control", plan)
            self.assertNotIn(result["status"], ("ok", "partial"))
        self.assertFalse(self.calls or self.house.review.pending)
        self.assertFalse(self.house.busy)

    async def test_privileged_scope_and_new_identity(self):
        self.points = [
            replace(self.light, eid=f"light.a{i}", identity=str(i)) for i in range(24)
        ]
        result = await self.new_turn().call("combined_control", BOTH)
        self.assertEqual(result["reason"], "separate_request")
        self.points = [self.light]

        async def replace_lights():
            self.points = [replace(self.light, identity="replacement")]

        self.assist.get = replace_lights
        result = await self.new_turn().call("combined_control", BOTH)
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.calls or self.house.busy)

    async def test_changed_tv_after_read_and_during_preflight(self):
        observed = await self.turn.call("television", dict(action="status"))
        self.assertEqual(observed["state"], "paused")
        self.player.attributes["app_name"] = "Another App"
        result = await self.turn.call("combined_control", BOTH)
        self.assertEqual(result["reason"], "changed")

        async def different_show():
            self.player.attributes["media_content_id"] = "new"

        self.assist.get = different_show
        result = await self.new_turn().call("combined_control", BOTH)
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.calls or self.house.busy)

    async def test_paired_gate_budget_and_policy(self):
        for k, v in (
            ("area", None),
            ("combined", False),
            ("native", False),
            ("playback", False),
            ("broken", True),
            ("used", True),
            ("sequence", 5),
        ):
            with patch.object(self.tools, k, v):
                result = await self.run_batch()
                self.assertTrue(
                    all(
                        r["status"] in ("one_command_at_a_time", "blocked")
                        for r in result.values()
                    )
                )
        self.t.paired.clear()
        self.assertEqual((await self.run_batch())["a"]["status"], "blocked")
        self.assertFalse(self.wire)
        self.turn.origin = ("unverified", "other", ROOM)
        self.assertEqual(
            (await self.turn.call("combined_control", BOTH))["status"], "blocked"
        )
        for k in ("playback", "follow_device_area"):
            with patch.dict(self.policy, {k: False}):
                self.assertEqual(
                    (await self.new_turn().call("combined_control", BOTH))["status"],
                    "blocked",
                )
        self.assertFalse(self.calls)

    async def test_missing_reply_never_replays(self):
        with patch("live_tools.async_read_event", side_effect=TimeoutError):
            res = await self.run_batch()
        self.assertEqual([v["status"] for v in res.values()], ["unconfirmed"] * 2)
        self.assertTrue(self.tools.broken and self.tools.used)
        self.assertEqual((await self.run_batch())["b"]["status"], "blocked")
        self.assertEqual(len(self.wire), 1)

    async def test_stale_or_failed_house_leg_preserves_tv_outcome(self):
        async def failure(domain, action, args, **kw):
            if domain == "light":
                raise OSError
            await self.service(domain, action, args, **kw)

        self.hass.services.async_call = failure
        results = await self.run_batch()
        self.assertEqual(results["a"]["status"], "unconfirmed")
        self.assertEqual(results["b"]["status"], "ok")
        self.assertTrue(self.turn.suppress_listening)
        self.assertFalse(self.house.busy)

    async def test_receipts_cannot_leak_or_fabricate_success(self):
        from live_tools import split_combined

        for bad in (
            {"status": "ok"},
            {"status": "partial", "television": {"status": "ok"}},
            {
                "status": "ok",
                "home_control": {"status": "ok", "confirmed": 1, "targets": 2},
            },
            {"status": "ok", "television": {"status": "ok", "_binding": "bad"}},
        ):
            self.assertTrue(
                all(r["status"] == "unconfirmed" for r in split_combined(bad).values())
            )

    async def test_cancellation_releases_both_reservations(self):
        ready = asyncio.Event()

        async def block(*args, **kwargs):
            ready.set()
            await asyncio.Event().wait()

        self.hass.services.async_call = block
        task = asyncio.create_task(self.run_batch())
        await asyncio.wait_for(ready.wait(), 0.5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.house.busy)
        self.assertTrue(self.turn.used)

    async def test_two_groups_with_show_learn_one_plan_and_recheck_every_target(self):
        from room_skills import Plan, Part
        from itertools import permutations

        points = [
            replace(
                device("light", f"Lamp {i}", room=room, state="on"),
                identity=f"id-{room}-{i}",
            )
            for room, count in ((ROOM, 5), (OTHER, 4), ("Guest Landing", 1))
            for i in range(count)
        ]
        self.points = points
        self.hass.services.async_call = self.selective_service
        calls = [
            proposal(
                "home_control",
                {
                    "steps": [
                        dict(kind="light", action="off", room=r)
                        for r in ("here", OTHER)
                    ]
                },
                "a",
            ),
            proposal("television", TV, "b"),
        ]
        phrase = "turn off the study lights, the landing lights, and unpause the show."
        book = await self.teach(phrase, calls)
        self.assertEqual(self.points[-1].state, "on")
        self.assertEqual(sum(p.state == "off" for p in self.points), 9)
        self.assertEqual(self.player.state, "playing")
        lesson = book.match(ROOM, phrase)
        self.assertIsNotNone(lesson, self.t.trace.data["calls"])
        self.assertEqual(lesson.count, 10)
        self.assertTrue(lesson.plan.matches(lesson.plan.phrase().lower()))
        for clauses in permutations(
            [
                "turn off the study lights",
                "turn off the landing lights",
                "resume the tv",
            ]
        ):
            self.assertEqual(book.match(ROOM, " and ".join(clauses)), lesson)
        self.assertEqual(
            book.match(
                ROOM,
                "turn off the lights in the study and the landing and resume the tv",
            ),
            lesson,
        )
        for wrong in (
            "don't " + phrase,
            phrase + " sounds good",
            phrase.replace("landing", "guest landing"),
            phrase.replace("off", "on"),
            phrase.replace("the landing lights, ", ""),
            phrase + " except the lamp",
            phrase.replace("unpause", "pause"),
            "turn off the landing lights and unpause the show",
        ):
            self.assertIsNone(book.match(ROOM, wrong), wrong)
        self.assertIsNone(book.match(OTHER, phrase))
        self.calls.clear()
        self.player.state = "paused"
        self.tools.learning = book
        for changed in (True, False):
            self.turn = self.new_turn()
            self.tools.sequence = 0
            self.tools.used = False
            self.points = points.copy()
            if changed:
                self.points[6] = replace(self.points[6], identity="moved")
            result = await self.tools.apply_skill(lesson)
            if changed:
                self.assertEqual(result["status"], "changed")
                self.assertEqual(self.calls, [])
                self.assertEqual(self.player.state, "paused")
            else:
                self.assertEqual(result["status"], "ok")
                self.assertEqual(len(self.calls), 3)
                self.assertEqual(self.points[-1].state, "on")
                self.assertEqual(sum(p.state == "off" for p in self.points), 9)
        # The same algorithm applies to any local suite, with no commissioning.
        p = Plan.compose(
            "West Bedroom",
            [Part("light", "off", r) for r in ("West Bedroom", "West Bathroom")],
            ("resume", "West Bedroom"),
        )
        self.assertTrue(
            p.matches(
                "turn off the west bedroom lights, the west bathroom lights, and unpause the show."
            )
        )
        self.assertFalse(
            p.matches(
                "turn off the west bedroom lights, the guest west bathroom lights, and unpause the show."
            )
        )

    async def selective_service(self, domain, action, args, **kw):
        if domain == "media_player":
            return await self.service(domain, action, args, **kw)
        self.calls.append((domain, action, args["entity_id"]))

        def adjust(p):
            if p.eid not in args["entity_id"]:
                return p
            state = {
                "turn_on": "on",
                "turn_off": "off",
                "close_cover": "closed",
                "open_cover": "open",
            }.get(action, p.state)
            attrs = {**p.attrs}
            if "brightness_pct" in args:
                attrs["level"] = args["brightness_pct"]
            if action in ("open_cover", "close_cover"):
                attrs["position_pct"] = 100 if action == "open_cover" else 0
            if "position" in args:
                attrs["position_pct"] = args["position"]
            return replace(p, state=state, attrs=attrs)

        self.points = [adjust(p) for p in self.points]

    async def test_mixed_six_steps_with_transport_same_room_repeated_and_value_scoped(
        self,
    ):
        from room_skills import Plan

        self.hass.services.async_call = self.selective_service
        steps = [
            dict(room=ROOM, kind="light", action="off", name="Desk"),
            dict(room=ROOM, kind="light", action="set", name="Lamp", value=26),
            dict(room="Landing", kind="shade", action="close"),
            dict(room="Gallery", kind="shade", action="set", value=35),
            dict(room="Hall", kind="light", action="on"),
            dict(room="Loft", kind="shade", action="open"),
        ]
        points = [
            replace(
                device(
                    "light" if s["kind"] == "light" else "cover",
                    s.get("name", "Fixture"),
                    room=s["room"],
                    kind=s["kind"],
                    state="on" if s["kind"] == "light" else "open",
                    dimmable=True,
                    position=True,
                ),
                identity=f"id-{i}",
            )
            for i, s in enumerate(steps)
        ]
        self.points = points
        calls = [
            proposal("home_control", {"steps": steps}, "a"),
            proposal("television", TV, "b"),
        ]
        clauses = [
            "turn off the desk",
            "set the study lamp to twenty-six percent",
            "close the landing shades",
            "set the gallery shades to 35%",
            "turn on the hall lights",
            "open the loft shades",
            "resume the tv",
        ]
        phrase = ", ".join(clauses[:-1]) + ", and " + clauses[-1]
        book = await self.teach(phrase, calls)
        lesson = book.match(ROOM, phrase)
        self.assertIsNotNone(lesson, self.t.trace.data["calls"])
        self.assertEqual(lesson.count, 7)
        self.assertEqual(lesson.plan, Plan.decode(json.dumps(lesson.plan.body)))
        self.assertEqual(book.match(ROOM, lesson.plan.phrase().lower()), lesson)
        self.assertEqual(book.match(ROOM, " and ".join(reversed(clauses))), lesson)
        for change in (
            "set the study lamp to 27%",
            "turn off the lamp",
            "don't change the study lamp",
            "open the loft shades",
        ):
            self.assertIsNone(
                book.match(ROOM, phrase.replace(clauses[1], change)), change
            )
        self.tools.learning = book
        self.tools.used = False
        methods = (await self.tools.recall("shade"))["past_methods"]
        self.assertEqual(len(methods), 1)
        self.assertNotIn("_binding", str(methods))
        self.player.state = "paused"
        self.calls.clear()
        for tamper in (True, False):
            self.turn = self.new_turn()
            self.tools.sequence = 0
            self.tools.used = False
            self.points = points.copy()
            if tamper:
                wire = lesson.plan.operation()[1]
                wire["home_control"]["steps"][1]["value"] = 27
                result = await self.tools.invoke_combined(wire, expected=lesson.stamp)
                self.assertEqual(result["home_control"]["status"], "changed")
                self.assertFalse(self.calls)
            else:
                result = await self.tools.apply_skill(lesson)
                self.assertEqual(result["status"], "ok")
                self.assertEqual(len(self.calls), 7)
        book.change(lesson.plan.id, {"action": "pause"})
        self.assertIsNone(book.match(ROOM, phrase))
        self.assertIsNone(book.match(ROOM, " and ".join(reversed(clauses))))

    async def teach(
        self, text="Turn off the landing lights and resume the TV.", calls=None
    ):
        import tempfile
        from pathlib import Path
        from room_skills import Learning

        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        self.t.mark("input_end")
        self.t.mark("submitted")
        self.t.trace.input(text, "complete", "realtime")
        await self.run_batch(calls)
        self.t.trace.finish("answer_written", None, self.t.times, False)
        book.observe(self.t.trace.data)
        return book

    async def test_semantic_learning_requires_a_real_pair_and_rechecks_its_identity(
        self,
    ):
        import tempfile
        from pathlib import Path
        from fast_control import CHIME, remember
        from room_skills import Learning, caption
        from live_session import generate
        from test_room_skills import Wire

        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        self.light = replace(self.light, room=ROOM)
        self.points = [self.light]
        self.tools.enable_programs(media=True)
        self.tools.enable_effect_review(AsyncMock(return_value="SELF_CONTAINED"))
        self.tools.learning = book
        words = (
            "Please extinguish the lights in here and let the television roll again."
        )
        self.t.trace.input(words, "complete", "realtime")
        self.t.mark("input_end")
        self.t.mark("submitted")
        results = await self.run_batch(
            [
                proposal(
                    "home_control",
                    dict(steps=[dict(kind="light", action="off", room="here")]),
                    "c",
                ),
                proposal("television", TV, "d"),
            ]
        )
        self.assertEqual([r["status"] for r in results.values()], ["ok", "ok"])
        self.t.trace.finish("answer_written", None, self.t.times, True)
        await remember(book, self.t.trace, None)
        exact = caption(self.t.trace.data)
        skill = book.match(ROOM, exact, semantic=True)
        self.assertIsNotNone(skill)
        self.assertIsNone(book.match(ROOM, exact))
        self.assertIsNone(book.match(OTHER, exact, semantic=True))
        self.assertIsNone(book.match(ROOM, exact + " later", semantic=True))
        self.assertIsNone(
            book.match(ROOM, exact.replace("extinguish", "raise"), semantic=True)
        )
        self.assertNotIn("extinguish", str(book.report()))
        self.assertNotIn(b"extinguish", book.path.read_bytes())
        self.assertIsNone(Learning(book.folder).match(ROOM, exact, semantic=True))
        self.assertEqual(skill.count, 2)
        for changed in (False, True):
            self.t = Turn(2, True, False)
            self.t.paired.set()
            self.t.trace = Record(None, 2, "s", self.t.start, "voice", "asr")
            self.t.trace.data["voice_area"] = ROOM
            self.t.trace.input(words, "complete", "realtime")
            self.turn = self.new_turn()
            self.player.state = "paused"
            self.points = [self.light]
            self.calls.clear()
            self.tools = Tools(None, None, self.t, True, None, native=True, area=ROOM)
            self.tools.combined = True
            self.tools.enable_programs(media=True)
            review = AsyncMock(
                side_effect=AssertionError("exact repeats cannot need another review")
            )
            self.tools.enable_effect_review(review)
            self.tools.learning = book
            wire = Wire()
            if changed:
                self.policy["apple_tvs"][ROOM] = "replacement"
                wire.answer()
            async with asyncio.timeout(2):
                await generate(
                    wire,
                    {},
                    self.t.offer,
                    self.t.mark,
                    tools=self.tools,
                    trace=self.t.trace,
                )
            review.assert_not_awaited()
            self.assertEqual(self.wire[-1]["name"], "combined_control")
            self.assertEqual(self.wire[-1]["args"]["_expect"], skill.stamp)
            if changed:
                self.assertFalse(self.calls)
                self.assertFalse(book.available(ROOM))
                self.assertEqual(wire.sent[-1]["response"]["tools"], [])
            else:
                self.assertEqual(len(self.calls), 2)
                self.assertTrue(self.tools.completed_locally)
                self.assertEqual(self.t.outgoing.get_nowait(), CHIME)
                self.assertEqual(
                    [m["type"] for m in wire.sent], ["input_audio_buffer.commit"]
                )

    async def test_pair_learns_and_rechecks_both_bound_targets(self):
        book = await self.teach()
        skill = book.match(ROOM, "turn off the landing lights and resume the tv")
        self.assertIsNotNone(skill)
        self.assertEqual(skill.count, 2)
        self.assertEqual(
            book.match(ROOM, "resume the tv and turn the landing lights off"), skill
        )
        self.assertEqual(len(book.report()["skills"]), 1)
        self.assertIn("TV", book.report()["skills"][0]["phrase"])
        for text in (
            "resume the tv",
            "turn off the landing lights",
            "turn on the landing lights and resume the tv",
            "turn off the landing lights and don't resume the tv",
            "turn off the landing lights and restart the show",
            "turn off the landing lights and resume the tv if the baby is asleep",
        ):
            self.assertIsNone(book.match(ROOM, text))
        self.assertIsNone(
            book.match(OTHER, "turn off the landing lights and resume the tv")
        )
        self.calls.clear()
        self.player.state = "paused"
        self.points = [self.light]
        for kind in ("light", "tv"):
            with self.subTest(kind=kind):
                self.turn = self.new_turn()
                self.tools.sequence = 0
                self.tools.used = False
                self.tools.learning = book
                self.points = [
                    replace(
                        self.light,
                        identity="unknown" if kind == "light" else self.light.identity,
                    )
                ]
                self.policy["apple_tvs"][ROOM] = "new" if kind == "tv" else "tv-device"
                result = await self.tools.apply_skill(skill)
                self.assertEqual(result["status"], "changed")
                self.assertFalse(self.calls)
        book.change(skill.plan.id, {"action": "pause"})
        self.assertFalse(book.available(ROOM))
        book.change(skill.plan.id, {"action": "forget"})
        self.assertFalse(book.report()["skills"])

    async def test_ambiguous_show_or_failed_leg_never_teaches(self):
        book = await self.teach(
            "Turn off the landing lights and restart or play the program."
        )
        self.assertFalse(book.report()["skills"])
        self.turn = self.new_turn()
        self.remote.state = "off"
        self.tools.used = False
        self.t.trace = Record(None, 2, "session", self.t.start, "voice", "asr")
        self.t.trace.data["voice_area"] = ROOM
        self.assertFalse((await self.teach()).report()["skills"])

    async def test_complete_direct_repeat_and_partial_explanation(self):
        from fast_control import CHIME, remember
        from live_session import generate
        from test_room_skills import Wire

        book = await self.teach()
        for i in range(2):
            self.calls.clear()
            self.points = [self.light]
            self.player.state = "paused"
            self.turn = self.new_turn()
            self.t = Turn(2 + i, True, False)
            self.t.paired.set()
            self.t.trace = Record(None, 2 + i, "session", self.t.start, "voice", "asr")
            self.t.trace.data["voice_area"] = ROOM
            self.t.trace.input(
                "Resume the TV and turn the landing lights off.", "complete", "realtime"
            )
            self.tools = Tools(None, None, self.t, True, None, native=True, area=ROOM)
            self.tools.combined = True
            self.tools.learning = book
            options = await self.tools.recall("tv")
            self.assertEqual(len(options["past_methods"][0]["together"]), 2)
            self.assertNotIn("_expect", str(options))
            wire = Wire()
            if i:

                async def no_tv(domain, action, args, **kw):
                    if domain == "media_player":
                        raise TimeoutError
                    await self.service(domain, action, args, **kw)

                self.hass.services.async_call = no_tv
                wire.answer()
            self.t.mark("input_end")
            ok = await asyncio.wait_for(
                generate(
                    wire,
                    {},
                    self.t.offer,
                    self.t.mark,
                    tools=self.tools,
                    trace=self.t.trace,
                ),
                1,
            )
            self.assertTrue(ok)
            self.assertIn("_expect", self.wire[-1]["args"])
            self.assertEqual(len(self.wire), 2 + i)
            if not i:
                self.assertEqual(self.t.outgoing.get_nowait(), CHIME)
                self.assertTrue(self.tools.completed_locally)
                self.assertEqual(
                    [m["type"] for m in wire.sent], ["input_audio_buffer.commit"]
                )
            else:
                self.assertFalse(self.tools.completed_locally)
                self.assertNotEqual(self.t.outgoing.get_nowait(), CHIME)
                req = wire.sent[-1]["response"]
                self.assertEqual(req["tools"], [])
                self.assertEqual(req["tool_choice"], "none")
                self.assertIn('"television": "unconfirmed"', req["instructions"])
                self.assertIn('"home_control": "verified"', req["instructions"])
            self.t.trace.finish("answer_written", None, self.t.times, True)
            await remember(book, self.t.trace, None)
            info = book.report()["skills"][0]
            self.assertEqual(info["attempts"], 2 + i)
            self.assertEqual(info["fast"], 1)
            self.assertEqual(info["no_generation"], 1)
        self.assertFalse(book.available(ROOM))

    async def test_alternate_controls_and_approvals_stay_separate(self):
        self.player.state = "playing"
        self.points = [
            replace(
                device(
                    "cover",
                    "Curtain",
                    room=ROOM,
                    kind="shade",
                    state="open",
                    position=True,
                ),
                identity="cover-a",
            )
        ]

        async def service(domain, action, args, **kw):
            if domain == "cover":
                self.assertEqual(action, "close_cover")
                self.points = [replace(self.points[0], state="closed")]
            else:
                await self.service(domain, action, args, **kw)

        self.hass.services.async_call = service
        results = await self.run_batch(
            [
                proposal(
                    "home_control",
                    dict(steps=[dict(kind="shade", action="close", room="here")]),
                    "h",
                ),
                proposal("television", dict(action="pause"), "t"),
            ]
        )
        self.assertEqual([r["status"] for r in results.values()], ["ok", "ok"])
        self.assertFalse(self.turn.suppress_listening)
        self.assertFalse(self.house.review.pending)

    async def test_report_only_verified_playback_for_pause(self):
        self.player.state = "playing"
        res = await self.run_batch(
            [batch()[0], proposal("television", {"action": "pause"}, "b")]
        )
        self.assertEqual(res["b"], {"status": "ok", "verified_playback": "paused"})
        self.assertFalse(self.turn.suppress_listening)
        report = evidence(self.t.trace.data)
        checks = [c for c in report["calls"] if c["name"] == "television"]
        self.assertEqual(len(checks), 2)
        for check in checks:
            self.assertEqual(check["verified_playback"], "paused")
            self.assertNotIn("playback_state", check)

    async def test_no_claim_on_sent_or_unrelated_playback_evidence(self):
        from live_tools import split_combined

        for result in [
            {"status": "sent", "verified_playback": "paused"},
            {"status": "unconfirmed", "verified_playback": "paused"},
            {"status": "ok", "_binding": "bad", "verified_playback": "paused"},
            {"status": "ok", "_binding": "3" * 64, "_area": ROOM, "state": "playing"},
            {
                "status": "ok",
                "_binding": "3" * 64,
                "_area": ROOM,
                "verified_playback": "playing",
            },
            {"status": "ok", "_binding": "3" * 64},
        ]:
            out = split_combined({"status": "partial", "television": result}, "pause")
            self.assertNotIn("verified_playback", out["television"])
            self.assertNotEqual(out["television"]["status"], "ok")

    async def test_review_separates_observation_and_effect(self):
        item = self.t.trace.begin("television", {"action": "status"}, "adapter")
        self.t.trace.end(item, dict(status="ok", state="paused", app="Private"))
        self.assertEqual(
            evidence(self.t.trace.data)["calls"][0]["playback_state"], "paused"
        )
        self.assertNotIn("Private", json.dumps(evidence(self.t.trace.data)))
        self.assertEqual(
            call_summary(
                dict(
                    layer="model",
                    name="television",
                    state="returned",
                    result=dict(status="not_executed", reason=["private"]),
                )
            )["status"],
            "not_executed",
        )
