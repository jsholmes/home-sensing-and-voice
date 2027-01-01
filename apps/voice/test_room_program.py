"""Synthetic room programs. Nothing here can reach a device or network."""

import asyncio
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import home_tools
import test_tv_audio as audio_case
import test_viewing as theater
from fixture_house import room_program as adapter
from live_session import tool_outputs
from test_combined import proposal
from test_native_house import device

ON = {"kind": "light", "action": "on", "room": "here"}
END = {"action": "end", "source": "current"}
LIGHT = {"steps": [ON]}
WORDS = "Switch the lights on and turn off the film."
PAIR = [
    proposal("home_control", LIGHT, "lights"),
    proposal("viewing_session", END, "screen"),
]


class ProgramCase(unittest.IsolatedAsyncioTestCase):
    # Reuse only simulation fixtures, not the original suite's tests.
    setUpRoom = theater.Session.setUp
    receiver = theater.Session.receiver
    control = theater.Session.control
    turn = theater.Session.turn
    pause = theater.Session.pause
    use_start = theater.Session.use_start

    def setUp(self):
        self.setUpRoom()
        self.policy["viewing"] = replace(theater.PROFILE, startup=True)
        self.policy.update(lights=True)
        self.light = replace(
            device("light", "Desk", room=theater.ROOM, state="off", dimmable=True),
            identity="fixture-lamp",
        )
        self.points = [self.light]
        self.house.points = lambda only=None: [
            p for p in self.points if only is None or p.eid in only
        ]
        self.hass.services.async_call = AsyncMock(side_effect=self.send)
        self.side = self.turn()
        self.side.assist.api = None
        self.side.assist.get = AsyncMock()
        self.writes = []

    async def send(self, domain, action, args, **kw):
        self.writes.append((domain, action))
        if domain == "media_player":
            return await self.pause(domain, action, args, **kw)
        self.log.append(domain + "." + action)
        self.points = [
            replace(p, state="on" if action == "turn_on" else "off")
            if p.eid in args["entity_id"]
            else p
            for p in self.points
        ]

    async def run_program(self, calls, words=WORDS):
        tools = theater.Session.tools(self, words, enable=False)
        tools.enable_viewing(startup=True)
        tools.combined = True
        tools.enable_tv_volume()
        tools.enable_programs(media=True)
        self.bridge = tools
        ch = theater.link.Channel()
        ch.reader, ch.writer = self.outgoing.reader, self.incoming
        server = asyncio.create_task(ch.serve("synthetic", self.side.call))
        try:
            return [
                json.loads(it["output"])
                async for it in tool_outputs({}, calls, tools, [], set())
            ]
        finally:
            self.outgoing.close()
            await asyncio.wait_for(server, 1)

    def audio_device(self):
        self.reads = 0
        self.sent = []
        self.ticks = 98
        self.metadata = {}
        self.callback = lambda: None
        self.hold = self.wire_timeout = self.bad = False

        async def receive(*args):
            return await audio_case.Audio.fake(self, *args)

        self.enterContext(patch.object(theater.tv_audio, "http", receive))

    async def test_pause_and_turn_down_in_one_preflight(self):
        self.audio_device()
        replies = await self.run_program(
            [
                proposal("television", {"action": "pause"}, "video"),
                proposal("tv_volume", {"action": "down", "value": 2}, "sound"),
            ],
            "Pause the movie and turn down the TV two clicks.",
        )
        self.assertEqual([x["status"] for x in replies], ["ok", "ok"])
        self.assertEqual(replies[0]["verified_playback"], "paused")
        self.assertEqual(replies[1]["level"], 48)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.log, ["pause"])
        self.assertFalse(self.house.busy)

    async def test_invalid_receiver_or_preset_blocks_first_write(self):
        for kw, expected in [
            ({"source": "GAME"}, "other_input"),
            ({"mute": "on"}, "receiver_muted"),
            ({}, "volume_limit"),
        ]:
            self.audio_device()
            self.metadata = kw
            self.side = self.turn()
            response = await self.explicit(
                ON,
                {"kind": "tv_volume", "action": "set", "value": 90},
                words="Turn the lights on and set the TV to 90.",
            )
            self.assertEqual(response["status"], expected)
            self.assertFalse(self.sent or self.writes)
            self.assertFalse(self.house.busy)

    async def test_receiver_race_does_not_clobber_user_adjustment(self):
        self.audio_device()

        def adjust():
            if self.reads == 2:
                self.ticks = 96

        self.callback = adjust
        result = await self.explicit(
            ON,
            {"kind": "tv_volume", "action": "movie"},
            words="Lights on and movie volume please.",
        )
        self.assertEqual([s["status"] for s in result["steps"]], ["ok", "changed"])
        self.assertEqual(self.log, ["light.turn_on"])
        self.assertFalse(self.sent)
        self.assertFalse(self.house.busy)

    async def test_app_inventory_cannot_type_a_query_or_start_playback(self):
        import room_program

        for words in (
            "Search for the Orbit app.",
            "Do we have the Orbit app on our TV?",
            "Is Orbit installed?",
        ):
            tools = theater.Session.tools(self, words, enable=False)
            tools.enable_programs(media=True)
            for action in ("show_search", "play_title"):
                self.assertFalse(
                    await room_program.compatible(
                        tools, [("video", dict(action=action, query="Orbit"))]
                    )
                )
        tools = theater.Session.tools(
            self, "Show me the search results for Blue Planet on TV.", enable=False
        )
        tools.enable_programs(media=True)
        self.assertTrue(
            await room_program.compatible(
                tools, [("video", dict(action="show_search", query="Blue Planet"))]
            )
        )

    async def test_movie_search_may_name_a_provider_app(self):
        import room_program

        for words in (
            "Search for Blue Planet in the Apple TV app.",
            "Search the Netflix app for Blue Planet.",
            "Find Blue Planet in the Netflix app please.",
            "Can you search in the Disney+ app for Blue Planet?",
        ):
            tools = theater.Session.tools(self, words, enable=False)
            tools.enable_programs(media=True)
            for action in ("show_search", "play_title"):
                self.assertTrue(
                    await room_program.compatible(
                        tools, [("video", dict(action=action, query="Blue Planet"))]
                    ),
                    words,
                )
        for words in (
            "Search for the Apple TV app.",
            "Find the Netflix app please.",
            "Is the Orbit app installed?",
            "Search for the Netflix app for my TV.",
            "Search the Netflix app for the Orbit app.",
            "Find the Orbit app in the Netflix app please.",
        ):
            self.assertTrue(room_program.app_inventory_question(words), words)

    async def test_app_search_reads_inventory_without_opening_a_source(self):
        self.player.attributes["source_list"] = ["Orbit", "App Store"]
        replies = await self.run_program(
            [proposal("find_tv_app", {"app": "Orbit TV"}, "lookup")],
            "Please search for the Orbit TV app.",
        )
        self.assertEqual(
            replies, [dict(status="ok", installed=False, store_available=True)]
        )
        self.assertFalse(self.writes or self.side.used)

    async def test_missing_installed_app_no_earlier_light_change(self):
        self.player.attributes["source_list"] = ["Apple TV", "YouTube"]
        result = await self.explicit(
            ON,
            {"kind": "television", "action": "open_app", "app": "YouTube TV"},
            words="Turn on the lights and open YouTube TV.",
        )
        self.assertEqual(result["status"], "not_found")
        self.assertFalse(self.writes)

    async def test_verified_launch_and_lighting(self):
        self.player.attributes.update(
            source_list=["Movies", "Netflix"], app_name="Movies"
        )

        async def select(domain, action, args, **kwargs):
            if domain == "media_player":
                self.assertEqual(action, "select_source")
                self.assertEqual(args["source"], "Netflix")
                self.log.append("launch")
                self.player.attributes["app_name"] = args["source"]
            else:
                await self.send(domain, action, args, **kwargs)

        self.hass.services.async_call = AsyncMock(side_effect=select)
        result = await self.explicit(
            {"kind": "television", "action": "open_app", "app": "Netflix"},
            ON,
            words="Open Netflix and turn the lights on.",
        )
        self.assertEqual([s["status"] for s in result["steps"]], ["ok", "ok"])
        self.assertTrue(result["steps"][0]["verified_app"])
        self.assertEqual(self.log, ["launch", "light.turn_on"])

    async def test_ambiguous_substitutions_and_unapproved_batch_do_nothing(self):
        for words, step in [
            (
                "Crack the windows to cool this room.",
                {"kind": "shade", "action": "set", "value": 20},
            ),
            (
                "Lower the projector screen like a shade.",
                {"kind": "shade", "action": "close"},
            ),
            ("Turn the game audio up.", {"kind": "tv_volume", "action": "up"}),
            (
                "Put it on the store.",
                {"kind": "television", "action": "open_app", "app": "App Store"},
            ),
        ]:
            self.side = self.turn()
            result = await self.explicit(ON, step, words=words)
            self.assertIn(
                result["status"], ("need_explicit_request", "separate_request")
            )
            self.assertFalse(self.side.used)
            self.assertFalse(self.writes)

    async def test_speaker_must_be_local_for_audio_plan(self):
        self.audio_device()
        request = {
            "steps": [ON, {"kind": "tv_volume", "action": "movie", "room": "Elsewhere"}]
        }
        reply = await self.side.call("room_prepare", request)
        self.assertNotEqual(reply["status"], "prepared")
        self.assertFalse(self.sent or self.writes)

    async def test_volume_cannot_share_a_motion_request(self):
        self.audio_device()
        data = await self.explicit(
            {"kind": "tv_volume", "action": "movie"},
            {"kind": "viewing", **END},
            words="Set the movie volume and turn off the TV.",
        )
        self.assertEqual(data["status"], "separate_request")
        self.assertFalse(self.writes or self.sent or self.log)

    async def test_mismatch_blocks_direct_and_parallel_proposals(self):
        for phrase, proposal_args, also in [
            (
                "Crack the windows.",
                {"kind": "shade", "action": "set", "value": 20},
                False,
            ),
            ("Open the windows and pause.", {"kind": "shade", "action": "open"}, True),
            (
                "Raise the spa temperature.",
                {"kind": "climate", "action": "set", "value": 85},
                False,
            ),
        ]:
            self.side = self.turn()
            calls = [
                proposal(
                    "home_control",
                    {"steps": [dict(proposal_args, room="here")]},
                    "home",
                )
            ]
            if also:
                calls.append(proposal("television", {"action": "pause"}, "tv"))
            result = await self.run_program(calls, phrase)
            self.assertTrue(all(r["status"] == "need_explicit_request" for r in result))
            self.assertFalse(self.writes or self.log)

    async def test_inconsistent_shade_position_stops_before_volume(self):
        self.relative_setup()
        self.audio_device()

        async def lower(domain, service, args, **kwargs):
            self.writes.append((domain, service))
            self.points[-1] = replace(self.points[-1], state="closed")

        self.hass.services.async_call = AsyncMock(side_effect=lower)
        result = await self.explicit(
            {"kind": "shade", "action": "close"},
            {"kind": "tv_volume", "action": "up", "value": 2},
            words="Lower the shades and turn the TV volume up two points.",
        )
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["steps"][0]["shade_states"], {"unknown": 1})
        self.assertEqual(result["steps"][1]["status"], "not_executed")
        self.assertFalse(self.sent)

    async def test_shades_down_and_volume_up(self):
        self.relative_setup()
        self.audio_device()

        async def lower(domain, service, args, **kwargs):
            self.writes.append((domain, service))
            self.points[-1] = replace(
                self.points[-1],
                state="closed",
                attrs=dict(self.points[-1].attrs, position_pct=0),
            )

        self.hass.services.async_call = AsyncMock(side_effect=lower)
        result = await self.explicit(
            {"kind": "shade", "action": "close"},
            {"kind": "tv_volume", "action": "up", "value": 2},
            words="Lower the shades and turn the TV volume up two points.",
        )
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["steps"][0]["shade_states"], {"closed": 1})
        self.assertEqual(result["steps"][1]["level"], 52)
        self.assertEqual(self.writes, [("cover", "close_cover")])
        self.assertEqual(len(self.sent), 1)

    async def test_absolute_volume_independent_of_other_action(self):
        self.relative_setup()
        self.audio_device()
        result = await self.explicit(
            {"kind": "tv_volume", "action": "set", "value": 54},
            {"kind": "shade", "action": "set", "value": 40},
            words="Lower the blinds to 40 percent, then set the TV volume to 54.",
        )
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["steps"][0]["action"], "set")
        self.assertEqual(result["steps"][0]["level"], 54)
        self.assertEqual(self.writes, [("Left", 40)])

    async def test_partial_shade_motion_cannot_become_full_closure(self):
        self.relative_setup()
        self.audio_device()
        result = await self.explicit(
            {"kind": "tv_volume", "action": "set", "value": 50},
            {"kind": "shade", "action": "close"},
            words="Lower the shades by ten percent and set the TV volume to 50.",
        )
        self.assertEqual(result["status"], "need_explicit_request")
        self.assertFalse(self.sent or self.writes or self.side.used)

    async def test_relative_shade_phrase_at_end_is_not_an_absolute_action(self):
        self.relative_setup()
        self.audio_device()
        result = await self.explicit(
            {"kind": "tv_volume", "action": "set", "value": 50},
            {"kind": "shade", "action": "close"},
            words="Set the TV volume to 50, and lower the shades by ten percent.",
        )
        self.assertEqual(result["status"], "need_explicit_request")
        self.assertFalse(self.sent or self.writes or self.side.used)

    async def test_shade_setting_unaffected_by_audio_modifier(self):
        self.relative_setup()
        self.audio_device()
        result = await self.explicit(
            {"kind": "tv_volume", "action": "down", "value": 2},
            {"kind": "shade", "action": "set", "value": 40},
            words="Turn the TV down a little and set the shades to 40 percent.",
        )
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["steps"][0]["level"], 48)
        self.assertEqual(self.writes, [("Left", 40)])

    async def test_shared_direction_applies_to_both_targets(self):
        self.relative_setup()
        self.audio_device()
        result = await self.explicit(
            {"kind": "light", "action": "set", "value": 20},
            {"kind": "tv_volume", "action": "up", "value": 2},
            words="Turn down the lights and TV volume.",
        )
        self.assertEqual(result["status"], "direction_conflict", result)
        self.assertFalse(self.sent or self.writes or self.side.used)

    async def test_receiver_direction_cannot_be_reversed_by_a_program(self):
        self.audio_device()
        result = await self.explicit(
            ON,
            {"kind": "tv_volume", "action": "up", "value": 4},
            words="Lights on, TV volume down four clicks.",
        )
        self.assertEqual(result["status"], "direction_conflict")
        self.assertFalse(self.sent or self.writes)
        self.assertFalse(self.side.used)

    async def test_speech_narrows_absolute_receiver_volume_in_a_program(self):
        self.audio_device()
        result = await self.explicit(
            ON,
            {"kind": "tv_volume", "action": "set", "value": 60},
            words="Turn on the lights and lower the volume to 60.",
        )
        self.assertEqual(result["status"], "direction_conflict")
        self.assertFalse(self.writes or self.sent)

    async def test_narrow_missing_countdown_name_from_current_speech(self):
        tools = theater.Session.tools(
            self, "Take thirty seconds off the tea timer.", enable=False
        )
        tools.enable_programs(media=True)
        tools._exchange = AsyncMock(return_value={"status": "ok"})
        await tools.invoke("timer", {"action": "subtract", "seconds": 30})
        self.assertEqual(tools._exchange.await_args.args[1]["name"], "tea")

    async def test_never_change_a_different_countdown(self):
        tools = theater.Session.tools(self, "Pause the tea timer.", enable=False)
        tools.enable_programs(media=True)
        tools._exchange = AsyncMock()
        r = await tools.invoke("timer", {"action": "pause", "name": "lunch"})
        self.assertEqual(r["status"], "need_explicit_request")
        tools._exchange.assert_not_awaited()

    async def test_no_nearest_device_substitutions_from_proposals(self):
        for words, tool, arguments in [
            (
                "Please search for the Orbit TV app.",
                "television",
                {"action": "open_app", "app": "Orbit TV"},
            ),
            (
                "Is Orbit installed?",
                "television",
                {"action": "open_app", "app": "Orbit"},
            ),
            ("Do we have Orbit?", "television", {"action": "open_app", "app": "Orbit"}),
            (
                "Check if Orbit is available.",
                "television",
                {"action": "open_app", "app": "Orbit"},
            ),
            ("Could I install it?", "television", {"action": "open_store"}),
            (
                "Open the shades and find the Orbit app.",
                "room_program",
                {
                    "steps": [
                        {"kind": "shade", "action": "open"},
                        {"kind": "television", "action": "open_app", "app": "Orbit"},
                    ]
                },
            ),
            (
                "Raise the screen.",
                "home_control",
                {"steps": [{"kind": "shade", "action": "open", "room": "here"}]},
            ),
            ("Skip the opening credits.", "television", {"action": "skip_forward"}),
            ("Play the next episode.", "television", {"action": "skip_forward"}),
            (
                "Skip back exactly thirty seconds.",
                "television",
                {"action": "skip_backward"},
            ),
            ("Suspend the game on the PS5.", "television", {"action": "pause"}),
            (
                "Keep the office at seventy until breakfast.",
                "home_control",
                {
                    "steps": [
                        {
                            "kind": "climate",
                            "action": "set",
                            "value": 70,
                            "room": "Office",
                        }
                    ]
                },
            ),
            (
                "Turn off the pool light.",
                "home_control",
                {"steps": [{"kind": "light", "action": "off", "room": "Pool"}]},
            ),
            (
                "Close the pool cover.",
                "home_control",
                {
                    "steps": [
                        {
                            "kind": "pool",
                            "action": "close",
                            "room": "Pool",
                            "name": "Cover",
                        }
                    ]
                },
            ),
            (
                "Don’t turn up the TV, just open the shades.",
                "tv_volume",
                {"action": "up"},
            ),
            ("Do not turn the TV down.", "tv_volume", {"action": "down"}),
            ("It’s too loud.", "tv_volume", {"action": "down"}),
            (
                "Turn the receiver up to maximum.",
                "tv_volume",
                {"action": "set", "value": 100},
            ),
            (
                "Turn off all the lights except the hall.",
                "home_control",
                {"steps": [{"kind": "light", "action": "off", "room": "all"}]},
            ),
            ("Switch the lamp off, actually leave it alone.", "home_control", LIGHT),
            ("Put the lights back exactly as they were.", "home_control", LIGHT),
            (
                "Lower the lights a little.",
                "home_control",
                {
                    "steps": [
                        {"kind": "light", "action": "set", "value": 20, "room": "here"}
                    ]
                },
            ),
            (
                "Can you change this thermostat to the winter schedule?",
                "home_control",
                {"steps": [{"kind": "climate", "action": "heat", "room": "here"}]},
            ),
        ]:
            with self.subTest(words=words):
                tools = theater.Session.tools(self, words, enable=False)
                tools.enable_tv_volume()
                tools.enable_programs(media=True)
                tools._exchange = AsyncMock(return_value={"status": "ok"})
                row = await tools.invoke(tool, arguments)
                self.assertEqual(row["status"], "need_explicit_request")
                tools._exchange.assert_not_awaited()

    async def test_still_allow_named_targets_and_direct_transport(self):
        for words, tool, arguments in [
            (
                "Open Search Party.",
                "television",
                {"action": "open_app", "app": "Search Party"},
            ),
            (
                "Open the App Store so I can install Orbit.",
                "television",
                {"action": "open_store"},
            ),
            (
                "Open the window shades.",
                "home_control",
                {"steps": [{"kind": "shade", "action": "open", "room": "here"}]},
            ),
            ("Skip ahead once.", "television", {"action": "skip_forward"}),
            ("Pause Apple TV.", "television", {"action": "pause"}),
            (
                "Open Disney Plus.",
                "television",
                {"action": "open_app", "app": "Disney+"},
            ),
            (
                "Set the office to seventy.",
                "home_control",
                {
                    "steps": [
                        {
                            "kind": "climate",
                            "action": "set",
                            "value": 70,
                            "room": "Office",
                        }
                    ]
                },
            ),
            (
                "Turn off the pool light.",
                "home_control",
                {
                    "steps": [
                        {
                            "kind": "pool",
                            "action": "off",
                            "room": "Pool",
                            "name": "Pool light",
                        }
                    ]
                },
            ),
            (
                "Turn the outdoor lights near the pool off.",
                "home_control",
                {"steps": [{"kind": "light", "action": "off", "room": "Garden"}]},
            ),
            ("A little quieter, please.", "tv_volume", {"action": "down"}),
            (
                "Turn the game room lights down to twenty.",
                "home_control",
                {
                    "steps": [
                        {
                            "kind": "light",
                            "action": "set",
                            "value": 20,
                            "room": "Game room",
                        }
                    ]
                },
            ),
        ]:
            with self.subTest(words=words):
                tools = theater.Session.tools(self, words, enable=False)
                tools.enable_tv_volume()
                tools.enable_programs(media=True)
                tools._exchange = AsyncMock(return_value={"status": "ok"})
                await tools.invoke(tool, arguments)
                tools._exchange.assert_awaited_once()

    async def test_status_includes_timer_name_and_read_is_nonmutating(self):
        tools = theater.Session.tools(
            self, "How much time is left on the tea timer?", enable=False
        )
        tools.enable_programs(media=True)
        tools._exchange = AsyncMock(return_value={"status": "ok"})
        await tools.invoke("timer", {"action": "status"})
        self.assertEqual(tools._exchange.await_args.args[1]["name"], "tea")
        self.assertFalse(tools.used)

    async def test_source_mismatch_precedes_all_other_steps(self):
        result = await self.explicit(
            ON,
            {"kind": "viewing", "action": "start", "source": "xbox"},
            words="Turn on the lights and switch from PS5 to Xbox.",
        )
        self.assertEqual(result["status"], "changed")
        self.assertEqual(self.log, ["view-status"])
        self.assertFalse(self.writes)

    async def test_valid_switch_from_player_is_guarded_on_both_reads(self):
        self.result = dict(theater.ACTIVE, source="xbox", status="sent")
        result = await self.explicit(
            ON,
            {"kind": "viewing", "action": "start", "source": "xbox"},
            words="Turn on the lights and switch from Apple TV to Xbox.",
        )
        self.assertEqual(result["status"], "sent")
        self.assertEqual(
            self.log,
            ["view-status", "light.turn_on", "view-status", "view-start xbox apple_tv"],
        )

    def relative_setup(self, one=40, two=65, shade=62):
        desk = replace(self.light, state="on", attrs={"level": one, "dimmable": True})
        table = replace(
            device(
                "light",
                "Table",
                room=theater.ROOM,
                state="on",
                level=two,
                dimmable=True,
            ),
            identity="table",
        )
        floor = replace(
            device(
                "light",
                "Floor",
                room=theater.ROOM,
                state="off",
                level=None,
                dimmable=True,
            ),
            identity="floor",
        )
        left = replace(
            device(
                "cover",
                "Left",
                room=theater.ROOM,
                state="open",
                kind="shade",
                position=True,
                position_pct=shade,
            ),
            identity="left",
        )
        self.points = [desk, table, floor, left]

        async def change(domain, service, data, **kwargs):
            value = data.get("brightness_pct", data.get("position"))
            key = "level" if domain == "light" else "position_pct"
            for idx, point in enumerate(self.points):
                if point.eid in data["entity_id"]:
                    self.writes.append((point.name, value))
                    self.points[idx] = replace(point, attrs={**point.attrs, key: value})

        self.hass.services.async_call = AsyncMock(side_effect=change)

    async def test_local_relative_changes_preserve_differences_and_dark_lamps(self):
        self.relative_setup()
        result = await self.explicit(
            {"kind": "light", "action": "adjust", "value": -5},
            {"kind": "shade", "action": "adjust", "value": -10},
            words="Dim these lights a little and drop the shades another ten percent.",
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            sorted(self.writes), [("Desk", 35), ("Left", 52), ("Table", 60)]
        )
        self.assertEqual(result["steps"][0]["confirmed"], 2)
        self.assertEqual(self.points[2].state, "off")

    async def test_relative_step_rechecks_initial_readings(self):
        self.relative_setup()
        arg = {"kind": "light", "action": "adjust", "value": 5, "room": "here"}
        ready = await self.side.call("room_prepare", {"steps": [arg]})
        self.assertEqual(ready["status"], "prepared")
        self.points[0] = replace(self.points[0], attrs={"level": 29, "dimmable": True})
        result = await self.side.call("room_run", {"indices": [0]})
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.writes)

    async def test_missing_or_out_of_range_observation_stops_the_whole_plan(self):
        for kwargs in [{"one": None}, {"two": 2}, {"shade": None}, {"shade": 9}]:
            self.side = self.turn()
            self.relative_setup(**kwargs)
            result = await self.explicit(
                {"kind": "light", "action": "adjust", "value": -5},
                {"kind": "shade", "action": "adjust", "value": -10},
                words="Dim these lights a little and drop the shades another ten percent.",
            )
            self.assertIn(result["status"], ("unavailable", "invalid_value"))
            self.assertFalse(self.writes)

    async def test_adjust_must_match_exact_local_target_direction_and_amount(self):
        for words, args in [
            ("Dim these lights a little.", {"value": 5}),
            ("Dim the lights by 10 percent.", {"value": -5}),
            ("Dim the lights to 10 percent.", {"value": -10}),
            ("Raise the lights by 10 points.", {"value": 10, "room": "Other"}),
            ("Dim the lights by 3 points.", {"value": -3, "name": "Table"}),
            ("Dim the lights in the hall a little.", {"value": -5}),
            ("Don’t lower the shades by 10 percent.", {"kind": "shade", "value": -10}),
            ("Lower the screen by 10 percent.", {"kind": "shade", "value": -10}),
            ("Dim the lights by 30 percent.", {"value": -30}),
        ]:
            with self.subTest(words=words):
                self.side = self.turn()
                self.relative_setup()
                result = await self.explicit(
                    {"kind": "light", "action": "adjust", **args}, words=words
                )
                self.assertIn(
                    result["status"], ("need_explicit_request", "invalid", "wrong_room")
                )
                self.assertFalse(self.writes)

    def simulate_probe_delay(self, seconds):
        clock = NS(now=20.0)
        self.enterContext(
            patch.object(adapter, "time", NS(monotonic=lambda: clock.now))
        )
        original = theater.viewing.session

        async def delayed(*args, **kw):
            result = await original(*args, **kw)
            if kw.get("probe"):
                clock.now += seconds
            return result

        self.enterContext(patch.object(theater.viewing, "session", delayed))
        return clock

    async def test_slow_preflight_expires_before_any_effect(self):
        self.simulate_probe_delay(2)
        results = await self.run_program(PAIR)
        self.assertEqual(self.log, ["view-status"])
        self.assertEqual([s["status"] for s in results], ["expired", "expired"])
        self.assertTrue(all(s["dispatched"] is False for s in results))
        self.assertFalse(self.writes or self.house.busy or self.bridge.program_ack)

    async def test_near_deadline_reserves_time_for_every_step(self):
        self.points.append(
            replace(
                device("fan", "Breeze", room=theater.ROOM, kind="fan"),
                identity="fake-fan",
            )
        )
        self.simulate_probe_delay(1.1)
        result = await self.explicit(
            ON,
            {"kind": "fan", "action": "on"},
            dict(kind="viewing", **END),
            words="Lights on, fan on and turn off the film.",
        )
        self.assertEqual(result["status"], "expired", result)
        self.assertEqual(self.log, ["view-status"])
        self.assertFalse(self.writes or self.house.busy)

    async def test_timely_preflight_leaves_room_for_both_actions(self):
        self.simulate_probe_delay(1.0)
        results = await self.run_program(PAIR)
        self.assertEqual([s["status"] for s in results], ["ok", "sent"])
        self.assertEqual(self.log[-1], "view-end apple_tv")

    async def test_deadline_rechecked_after_each_step(self):
        clock = self.simulate_probe_delay(0.4)
        self.points.append(
            replace(
                device("fan", "Breeze", room=theater.ROOM, kind="fan"),
                identity="fake-fan",
            )
        )

        async def delayed(*args, **kw):
            await self.send(*args, **kw)
            clock.now += 1.3

        self.hass.services.async_call.side_effect = delayed
        result = await self.explicit(
            ON,
            {"kind": "fan", "action": "on"},
            dict(kind="viewing", **END),
            words="Lights on, fan on and turn off the film.",
        )
        self.assertEqual(
            [s["status"] for s in result["steps"]], ["ok", "expired", "not_executed"]
        )
        self.assertEqual(self.log, ["view-status", "light.turn_on"])
        self.assertFalse(self.house.busy or self.bridge.program_ack)

    def test_budget_fits_transport_for_all_lengths(self):
        for length in range(1, 7):
            budget = adapter.run_budget(length, True)
            self.assertLess(budget, 9)
            self.assertGreater(budget, adapter.reserve_for_tail(length))
            self.assertEqual(adapter.run_budget(length, False), 7.5)

    async def test_coordinated_shutdown(self):
        results = await self.run_program(PAIR)
        self.assertEqual([r["status"] for r in results], ["ok", "sent"])
        self.assertEqual(
            self.log,
            [
                "view-status",
                "light.turn_on",
                "view-status",
                "pause",
                "view-end apple_tv",
            ],
        )
        self.assertFalse(self.house.busy)
        self.assertTrue(self.side.used)
        self.assertTrue(self.bridge.used)

    def test_end_film_is_player_specific(self):
        self.assertEqual(
            home_tools.viewing_request("Turn off the movie.", theater.ROOM), "apple_tv"
        )

    async def explicit(self, *steps, words=WORDS):
        return (
            await self.run_program(
                [proposal("room_program", {"steps": list(steps)}, "program")], words
            )
        )[0]

    async def test_model_generated_program_and_empty_repeat(self):
        self.points = [replace(self.light, state="on")]
        self.player.state = "paused"
        result = await self.explicit(ON, dict(kind="viewing", **END))
        self.assertEqual(result["status"], "sent")
        self.assertTrue(result["steps"][0]["already"])
        self.assertEqual(self.log, ["view-status", "view-status", "view-end apple_tv"])
        self.assertEqual(self.bridge.program_ack, "Done.")
        self.assertEqual(
            (await self.side.call("room_run", {"indices": [0, 1]}))["status"], "blocked"
        )

    async def test_status_conflicts_before_dispatch(self):
        self.status = dict(theater.ACTIVE, source="xbox")
        self.source = "G1"
        results = await self.run_program(PAIR)
        self.assertEqual([r["status"] for r in results], ["other_input"] * 2)
        self.assertFalse(self.writes)
        self.assertEqual(self.log, ["view-status"])

    async def test_missing_or_misdirected_commands_fail_closed(self):
        for text in (
            "Don't switch on the lights and turn off the film.",
            "Would it turn off the film if I turned on the lights?",
            "Turn on the lights and turn off the TV in another room.",
            "Turn up the sound and switch off the film.",
            "Turn off the lights and turn off the film.",
            "Turn on the lights and pause the movie.",
            "Turn on the lights but leave the movie on.",
            "Turn off the movie.",
            "",
            None,
        ):
            with self.subTest(text=text):
                self.side = self.turn()
                r = await self.run_program(PAIR, text)
                self.assertEqual(r[0]["status"], "need_explicit_request")
        self.assertFalse(self.log)
        self.assertFalse(self.writes)

    async def test_stop_on_light_failure(self):
        self.hass.services.async_call.side_effect = OSError("fake")
        out = await self.run_program(PAIR)
        self.assertEqual(out[0]["status"], "unconfirmed")
        self.assertEqual(out[1]["status"], "not_executed")
        self.assertEqual(self.log, ["view-status"])
        self.assertIsNone(self.bridge.program_ack)
        self.assertFalse(self.house.busy)

    async def test_revalidation_after_lighting(self):
        async def change(*args, **kwargs):
            await self.send(*args, **kwargs)
            self.status = dict(theater.ACTIVE, source="ps5")
            self.source = "G2"

        self.hass.services.async_call.side_effect = change
        out = await self.run_program(PAIR)
        self.assertEqual(out[0]["status"], "ok")
        self.assertIn(out[1]["status"], ["other_input", "changed"])
        self.assertEqual(self.log, ["view-status", "light.turn_on", "view-status"])
        self.assertIsNone(self.bridge.program_ack)

    async def test_no_branch_tampering_or_reuse(self):
        args = {"steps": [dict(ON, when="lights_on")]}
        result = await self.side.call("room_prepare", args)
        self.assertEqual(result, {"status": "prepared", "facts": {"lights": "off"}})
        for req in ([0], [0, 0], [True], []):
            result = await self.side.call("room_run", {"indices": req})
            self.assertNotEqual(result["status"], "ok")
        self.assertFalse(self.writes)

    async def test_fresh_confirmation_required(self):
        args = {"steps": [ON]}
        self.assertEqual(
            (await self.side.call("room_prepare", args))["status"], "prepared"
        )
        self.points = [replace(self.light, identity="replacement")]
        late = await self.side.call("room_run", {"indices": [0]})
        self.assertEqual(late["status"], "changed")
        self.assertFalse(self.writes)
        self.side = self.turn()
        await self.side.call("room_prepare", args)
        self.side.room_plan.deadline = 0
        self.assertEqual(
            (await self.side.call("room_run", {"indices": [0]}))["status"], "expired"
        )
        self.assertFalse(self.writes)

    async def test_three_instructions_with_a_runtime_branch(self):
        self.points.append(
            replace(
                device("fan", "Air", room=theater.ROOM, kind="fan"), identity="fake-fan"
            )
        )
        result = await self.explicit(
            dict(ON, when="lights_off"),
            {"kind": "fan", "action": "on", "when": "paused"},
            {"kind": "television", "action": "pause", "when": "playing"},
            words="Check this room.",
        )
        self.assertEqual(
            [r["status"] for r in result["steps"]], ["ok", "skipped", "ok"]
        )
        self.assertEqual(result["steps"][-1]["verified_playback"], "paused")
        self.assertEqual(self.log, ["light.turn_on", "pause"])

    async def test_local_read_only_guard_does_not_need_a_tv_write(self):
        result = await self.explicit(dict(ON, when="playing"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.log, ["light.turn_on"])

    async def test_read_only_light_guard_on_tv_command(self):
        result = await self.explicit(
            {"kind": "television", "action": "pause", "when": "lights_off"}
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.log, ["pause"])

    async def test_changed_read_only_condition_invalidates_plan(self):
        ready = await self.side.call(
            "room_prepare", {"steps": [dict(ON, when="playing")]}
        )
        self.assertEqual(ready["status"], "prepared")
        self.player.state = "paused"
        result = await self.side.call("room_run", {"indices": [0]})
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.writes)

    async def test_guard_unknown_does_not_mean_off(self):
        self.points = [replace(self.light, state="unavailable")]
        result = await self.explicit(
            {"kind": "television", "action": "pause", "when": "lights_off"}
        )
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(self.writes)

    async def test_guard_reads_only_the_speaking_room(self):
        self.points.append(
            replace(
                self.light,
                eid="light.other",
                room="Remote",
                identity="fixture-other",
                state="on",
            )
        )
        result = await self.explicit(dict(ON, when="lights_off"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.log, ["light.turn_on"])

    async def test_wake_prefix_and_comma(self):
        data = await self.run_program(
            PAIR, "Hey Jarvis, turn on the lights in here, and turn off the movie."
        )
        self.assertEqual([r["status"] for r in data], ["ok", "sent"])

    async def test_cannot_redirect_here_with_an_explicit_foreign_target(self):
        result = await self.explicit(
            dict(ON, room="Remote"),
            dict(kind="viewing", **END),
            words="Turn on the lights here and turn off the movie.",
        )
        self.assertEqual(result["status"], "need_explicit_request")
        self.assertFalse(self.log)

    async def test_false_condition_no_effects(self):
        result = await self.explicit(dict(ON, when="lights_on"))
        self.assertEqual(result["status"], "skipped")
        self.assertFalse(self.writes)

    async def test_unsafe_or_unsupported_blocks_whole_plan(self):
        for extra in [
            {"kind": "scene", "action": "activate"},
            {"kind": "light", "action": "on", "room": "all"},
            {"kind": "light", "action": "on", "entity_id": "raw"},
            {"kind": "viewing", "action": "end", "when": "paused"},
            {"kind": "switch", "action": "off"},
            {"kind": "fan", "action": "on", "room": "Unknown"},
            {"kind": "light", "action": "on", "when": "invalid"},
            {"kind": "light", "action": "set", "value": True},
            {"kind": "web_lookup", "action": "find"},
            {"kind": "television", "action": "wake"},
        ]:
            with self.subTest(extra=extra):
                self.side = self.turn()
                result = await self.explicit(ON, extra)
                self.assertNotIn(result["status"], ("ok", "sent", "partial"))
        self.assertFalse(self.writes)
        self.assertFalse(self.log)

    async def test_mixed_web_never_invokes_a_tool_or_an_action(self):
        result = await self.run_program(
            PAIR + [proposal("web_lookup", {"kind": "fact", "query": "public"}, "web")]
        )
        self.assertEqual([r["status"] for r in result], ["one_command_at_a_time"] * 3)
        self.assertFalse(self.log)
        self.assertFalse(self.writes)

    async def test_busy_viewing_has_no_early_effects(self):
        with self.house.reserve([theater.PEER]):
            result = await self.run_program(PAIR)
            self.assertEqual(result[0]["status"], "busy")
        self.assertFalse(self.writes)

    async def test_handled_word_order_and_startup(self):
        out = await self.run_program(
            list(reversed(PAIR)), "Turn off the movie and turn on the lights."
        )
        self.assertEqual([r["status"] for r in out], ["sent", "ok"])
        self.side = self.turn()
        self.points = [self.light]
        self.log = []
        self.use_start()
        self.result = dict(theater.OFF, status="sent", source="xbox")
        data = await self.explicit(
            ON,
            {"kind": "viewing", "action": "start", "source": "xbox"},
            words="Turn on the lights and start the Xbox.",
        )
        self.assertIn("view-start xbox off", self.log)
        self.assertEqual(self.writes[-1][0], "light")
        self.assertEqual(data["steps"][-1]["status"], "sent")

    async def test_cross_turn_and_bad_origin(self):
        await self.side.call("room_prepare", {"steps": [ON]})
        self.assertEqual(
            (await self.turn().call("room_run", {"indices": [0]}))["status"], "blocked"
        )
        self.side.origin = ("other", "other", "other")
        self.assertEqual(
            (await self.side.call("room_run", {"indices": [0]}))["status"], "blocked"
        )
        self.assertFalse(self.writes)


class StopwatchCase(unittest.IsolatedAsyncioTestCase):
    def test_room_clock_isolated_idempotent_no_drift(self):
        from room_program import Stopwatch

        watch = Stopwatch()
        with patch(
            "time.monotonic", side_effect=[5, 6, 9, 10, 13, 19, 20, 29, 30, 32, 33, 40]
        ):
            self.assertEqual(watch.call("Den", "start")["elapsed_seconds"], 0)
            self.assertEqual(watch.call("Hall", "status")["status"], "not_started")
            self.assertTrue(watch.call("den", "start")["already"])
            self.assertEqual(watch.call("Den", "lap")["lap_seconds"], 5)
            self.assertEqual(watch.call("Den", "lap")["lap_seconds"], 3)
            self.assertEqual(watch.call("Den", "pause")["elapsed_seconds"], 14)
            self.assertEqual(watch.call("Den", "status")["elapsed_seconds"], 14)
            self.assertEqual(watch.call("Den", "resume")["elapsed_seconds"], 14)
            self.assertEqual(watch.call("Den", "stop")["elapsed_seconds"], 15)
            self.assertEqual(watch.call("Den", "status")["elapsed_seconds"], 15)
            self.assertEqual(watch.call("Den", "reset")["elapsed_seconds"], 0)
            self.assertEqual(watch.call("Den", "status")["status"], "not_started")

    async def test_stopwatch_bound_to_paired_room(self):
        from live_tools import Tools
        from room_program import Stopwatch

        watch = Stopwatch()
        turn = NS(paired=asyncio.Event(), finished=asyncio.Event())
        a = Tools(None, None, turn, True, None, native=True, area="Den")
        a.enable_programs(watch)
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "start"}))["status"], "blocked"
        )
        turn.paired.set()
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "start", "room": "Hall"}))[
                "status"
            ],
            "invalid",
        )
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "start"}))["state"], "running"
        )
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "stop"}))["status"], "blocked"
        )
        self.assertFalse(a.sequence)
