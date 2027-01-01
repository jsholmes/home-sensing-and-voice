"""The capability catalog is executable specification, never a device client."""

import itertools
import json
import unittest
from unittest.mock import patch

import household_goals as goals
import goal_review as review
import room_program as program


class Catalog(unittest.TestCase):
    def setUp(self):
        self.index = {g.words: g for g in goals.goals()}
        self.tools = goals.tools_for()

    def test_report_escapes_markup_and_excludes_raw_choices(self):
        raw = "secret sentinel </script><script>alert(1)</script>"
        choices = review.evaluate({"0": {"speech": raw}})
        report = goals.guide([{"request": "</script><script>"}], choices, review.NOTES)
        self.assertNotIn("secret sentinel", report)
        self.assertNotIn("</script><script>", report)
        self.assertNotIn("__GUIDE_PAYLOAD__", report)
        self.assertIn("default-src 'none'", report)
        self.assertEqual(report.count("<script"), 2)

    def test_proposal_with_exact_named_start_has_a_precondition(self):
        row = self.index["Switch from Apple TV to Xbox."]
        calls = goals.expected(row)
        self.assertNotIn("_from", calls[0][1])
        self.assertEqual(
            review.translated(self.tools, row.words, calls)[0][1]["_from"], "apple_tv"
        )

    def test_held_out_mixed_requests(self):
        for words, expected, accepted in [
            ("Raise the blinds by 5 points.", "shade.adjust=5", True),
            ("Dim the lights to five percent.", "light.set=5", True),
            (
                "Dim the lights a little and lower the blinds by 5 percent.",
                "light.adjust=-5+shade.adjust=-5",
                True,
            ),
            (
                "Pause Apple TV and take the sound down two points.",
                "tv.pause+volume.down=2",
                True,
            ),
            (
                "Open YouTube and set the lights to twenty percent.",
                "tv.open_app=YouTube+light.set=20",
                True,
            ),
            (
                "Turn the movie off and turn the lights on.",
                "light.on+view.end.apple_tv",
                True,
            ),
            ("Can you skip past the credits?", "tv.skip_forward", False),
            ("Put it on my Xbox and load my saved game.", "view.start.xbox", False),
            ("Dim the lights a little.", "light.set=5", False),
        ]:
            row = goals.Goal(-1, "variations", "C", expected, words, "check")
            check = goals.supported(self.tools, goals.expected(row), row.words)
            self.assertEqual(check == "accepted", accepted, words)

    def test_whole_catalog_against_paired_contract(self):
        with (
            patch("socket.create_connection", side_effect=AssertionError),
            patch.object(
                goals.live_tools.Tools, "_exchange", side_effect=AssertionError
            ),
        ):
            profiles = {p: goals.tools_for(p) for p in ("cinema", "panel")}
            data = goals.catalog()
            self.assertGreaterEqual(len(data), 320)
            self.assertGreaterEqual(len({d["area"] for d in data}), 14)
            self.assertEqual(set(goals.LABELS.values()), {d["status"] for d in data})
            for row in self.index.values():
                with self.subTest(case=row.number):
                    entry = data[row.number]
                    self.assertEqual(entry["request"], row.words)
                    calls = goals.expected(row)
                    if row.status in "GS":
                        self.assertEqual((entry["check"], calls), ("no_effect", []))
                    else:
                        self.assertEqual(entry["check"], "accepted")
                        if calls[0][0] not in ("temp", "clock"):
                            self.assertEqual(
                                review.grade(row, calls, profiles[row.profile]), "match"
                            )

    def test_fixture_cases_include_qualifiers(self):
        for words, expected in [
            ("Play Arrival from 2016.", {"year": 2016, "query": "Arrival"}),
            (
                "Play the album Kind of Blue in the office.",
                {"kind": "album", "room": "Office"},
            ),
            ("Recommend a mystery we haven’t watched.", {"unseen_only": True}),
            ("What’s the humidity in this room?", {"room": "here"}),
        ]:
            _, a = goals.expected(self.index[words])[0]
            self.assertTrue(expected.items() <= a.items())

    def test_capability_advertisement_does_not_leak_across_profiles(self):
        for profile, media, can_sound, can_start in [
            ("cinema", True, True, True),
            ("panel", True, False, False),
            ("cinema", False, False, True),
        ]:
            tools = goals.tools_for(profile, media=media)
            self.assertIsNone(tools.reader)
            self.assertIsNone(tools.writer)
            s = {x["name"]: x["parameters"] for x in tools.specs}
            fields = s["room_program"]["properties"]["steps"]["items"]["properties"]
            self.assertEqual("tv_volume" in fields["kind"]["enum"], can_sound)
            self.assertEqual("app" in fields, media)
            self.assertEqual(
                "start" in s["viewing_session"]["properties"]["action"]["enum"],
                can_start,
            )
            self.assertEqual("exit_path" in s, can_start and media)
            self.assertNotIn("call_service", s)

    def test_first_choice_scoring_uses_exact_targets_arguments_and_no_extras(self):
        for words, tool, args in [
            (
                "Play Arrival from 2016.",
                "video",
                {"query": "Arrival", "action": "play_title"},
            ),
            (
                "Set the office to 70 degrees.",
                "home_control",
                {
                    "steps": [
                        {"kind": "climate", "room": "Den", "action": "set", "value": 70}
                    ]
                },
            ),
            (
                "Turn on the kitchen lights, close the office shades and pause this TV.",
                "television",
                {"action": "pause"},
            ),
            (
                "If the TV is playing, turn on the lights.",
                "home_control",
                {"steps": [{"kind": "light", "room": "here", "action": "on"}]},
            ),
        ]:
            self.assertEqual(
                review.grade(self.index[words], [(tool, args)], self.tools), "mismatch"
            )
        for raw in (None, {}, {"error": "timeout"}, [1], [[{}, {}]], {"speech": ""}):
            self.assertEqual(
                review.grade(self.index["Open Netflix."], raw, self.tools), "unknown"
            )
        self.assertEqual(
            review.grade(
                self.index["Crack the windows to cool this room."],
                [
                    (
                        "home_control",
                        {
                            "steps": [
                                {"kind": "shade", "action": "open", "room": "here"}
                            ]
                        },
                    )
                ],
                self.tools,
            ),
            "blocked",
        )
        self.assertEqual(
            review.grade(
                self.index["What’s the TV volume?"],
                [("tv_volume", {"action": "up"})],
                self.tools,
            ),
            "blocked",
        )
        self.assertEqual(
            review.grade(
                self.index["What’s the weather outside?"],
                [("tv_volume", {"action": "up"})],
                self.tools,
            ),
            "unexpected",
        )

    def test_real_program_composition_matrix(self):
        # Products of capabilities, with compatible ordering and branch facts.
        # No generated code, tools, IO, or fake service success.
        count = 0
        for light, fan, shade, media, audio in itertools.product(
            (None, "light.on", "light.off", "light.set=30"),
            (None, "fan.on", "fan.off", "fan.set=50"),
            (None, "shade.open", "shade.close", "shade.set=25"),
            (None, "tv.resume", "tv.pause", "tv.open_app=Music"),
            (None, "volume.set=32", "volume.down=2", "volume.movie"),
        ):
            parts = [goals.operation(x) for x in (light, fan, shade, media, audio) if x]
            if len(parts) < 2:
                continue
            pack = [
                dict(a, kind=goals.PROGRAM[n]) if n != "home_control" else a
                for n, a in parts
            ]
            steps, _ = program.compile_calls(
                self.tools, [("room_program", {"steps": pack})]
            )
            self.assertEqual(len(steps), len(parts))
            self.assertEqual(program.select(steps, {}), list(range(len(parts))))
            devices = [a for n, a in parts if n == "home_control"]
            direct = ([("home_control", {"steps": devices})] if devices else []) + [
                (n, a) for n, a in parts if n != "home_control"
            ]
            self.assertLessEqual(len(direct), 4)
            self.assertEqual(program.compile_calls(self.tools, direct)[0], steps)
            count += 1
        self.assertEqual(count, 4**5 - 1 - 5 * 3)

    def test_no_unverified_lookups_or_arbitrary_execution(self):
        row = self.index["Open Netflix."]
        for name, args in [
            ("script", {"code": "anything"}),
            ("home_control", {"steps": []}),
            (
                "room_program",
                {
                    "steps": [
                        dict(kind="television", action="open_app", app="App Store")
                    ]
                },
            ),
            ("tv_volume", {"action": "set", "value": True}),
        ]:
            self.assertEqual(review.grade(row, [(name, args)], self.tools), "blocked")
        with self.assertRaises(ValueError):
            review.evaluate({"-1": {}})
        result = review.evaluate({str(row.number): {"speech": "synthetic sentinel"}})
        self.assertNotIn("sentinel", json.dumps(result))

    def test_active_false_and_unknown_initial_conditions(self):
        row = self.index[
            "Dim to 30 percent if the movie is playing and turn off the fan either way."
        ]
        records = goals.variants(goals.expected(row))
        branches = {r["facts"]["playback"]: r for r in records}
        self.assertEqual(branches["playing"]["indices"], [0, 1])
        self.assertEqual(branches["paused"]["indices"], [1])
        self.assertEqual(branches["unknown"]["result"], "unavailable")
        self.assertEqual(branches["unknown"]["indices"], [])

    def test_step_order_preserved_and_no_secret_material(self):
        row = self.index["Turn off the lights and the fan, then close the blinds."]
        calls = goals.expected(row)
        calls[0][1]["steps"].reverse()
        self.assertEqual(review.grade(row, calls, self.tools), "mismatch")
        data = json.dumps(goals.catalog())
        for word in ("password=", "bearer ", "access_token", "://", "device_id"):
            self.assertNotIn(word, data.lower())
