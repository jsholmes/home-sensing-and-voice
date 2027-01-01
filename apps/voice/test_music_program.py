"""Single resolved music starts with optional speaker and lamp steps. No HA."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import test_native_house as fake
import test_viewing as av
from fixture_house.household import Household

SONG = "track/" + "a" * 22
START = dict(action="play", spotify=SONG)


class Speakers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fake.DispatchTests.setUp(self)
        self.house.policy.update(
            satellite_id="s",
            playback=True,
            native_assist=True,
            lights=True,
            follow_device_area=True,
            house_scope=True,
        )
        sp = fake.device(
            "media_player",
            "Sound",
            kind="speaker",
            platform="sonos",
            state="idle",
            volume=12,
            grouped=False,
        )
        lamp = fake.device("light", "Wall", dimmable=True, level=32, state="on")
        off = fake.device("light", "Desk", dimmable=True, state="off")
        self.records = [replace(p, identity="unique" + p.eid) for p in (sp, lamp, off)]
        self.eid = sp.eid
        self.house.policy["players"] = {self.eid: sp.room}
        self.attrs = dict(
            group_members=[sp.eid], is_volume_muted=False, volume_level=0.12
        )
        self.player = NS(state="idle", attributes=self.attrs)
        self.house.hass.states = {sp.eid: self.player}
        self.after = lambda: None
        self.played = True
        self.lost = False
        self.turn = self.fresh()

    def fresh(self):
        h = self.house
        legacy = Household(
            h.here,
            lambda: [],
            lambda: {self.eid: (h.here, self.player)},
            self.play,
            allow_playback=True,
        )
        with patch("fixture_house.home_runtime.Assist", return_value=self.assist):
            turn = fake.HouseholdTurn(h, legacy, None, lambda: None)
        turn.origin = ("example", "s", h.here)
        return turn

    async def play(self, eid, service, args):
        self.assertEqual(eid, self.eid)
        self.assertNotIn(eid, self.house.busy)
        self.calls.append(service)
        if self.played:
            self.player.state = "playing"
        self.after()
        return self.played

    async def effect(self, domain, service, args, **opts):
        self.calls.append(service)
        for i, p in enumerate(self.records):
            if p.eid not in args["entity_id"]:
                continue
            self.assertIn(p.eid, self.house.busy)
            if service == "volume_set":
                if self.lost:
                    raise TimeoutError
                self.attrs["volume_level"] = args["volume_level"]
                self.records[i] = replace(
                    p, attrs=dict(p.attrs, volume=round(100 * args["volume_level"]))
                )
            else:
                self.assertEqual((domain, service), ("light", "turn_on"))
                self.records[i] = replace(
                    p, attrs=dict(p.attrs, level=args["brightness_pct"])
                )
        self.after()

    async def go(self, **mods):
        result = await self.turn.call("music", dict(START, **mods))
        self.assertNotIn(self.eid, str(result))
        self.assertNotIn(SONG, str(result))
        return result

    async def test_volume_before_one_start_dim_only_after_verified_play(self):
        r = await self.go(volume=18, dim=True, if_idle=True)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(self.calls, ["volume_set", "play_media", "turn_on"])
        self.assertEqual(self.records[1].attrs["level"], 27)
        self.assertEqual(self.records[2].state, "off")
        self.assertTrue(self.turn.suppress_listening)
        self.assertEqual((await self.go(volume=18))["status"], "blocked")
        self.assertFalse(self.house.busy)

    async def test_real_protocol_to_synthetic_speaker(self):
        import asyncio
        from fixture_house import link

        t = av.Session.tools(
            self, "Dim the lights and start my music at volume 18.", enable=False
        )
        t.enable_programs(media=True)
        self.attrs["queue_size"] = 1
        channel = link.Channel()
        channel.reader, channel.writer = self.outgoing.reader, self.incoming
        task = asyncio.create_task(channel.serve("synthetic", self.turn.call))
        try:
            result = await t.invoke("music", dict(action="play", dim=True, volume=18))
            self.assertEqual(result.get("status"), "ok", result)
            self.assertEqual(self.calls, ["volume_set", "media_play", "turn_on"])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_active_viewing_room_cannot_be_interrupted(self):
        h = self.house
        h.policy["viewing"] = NS(room=h.here)
        with (
            patch(
                "fixture_house.viewing.resources",
                return_value=(("viewing:" + h.here,), None, None, 3),
            ),
            patch(
                "fixture_house.viewing.session",
                new=AsyncMock(return_value={"_observed": "apple_tv"}),
            ),
        ):
            result = await self.go(if_idle=True)
            self.assertEqual(result["status"], "check_viewing", result)
        self.assertFalse(self.calls)
        self.assertFalse(h.busy)

    async def test_independent_playback_denials_and_mixed_fixtures(self):
        for field in ("native_assist", "playback", "lights", "follow_device_area"):
            self.turn = self.fresh()
            self.house.policy[field] = False
            result = await self.go(dim=True)
            self.assertNotEqual(result["status"], "ok", field)
            self.house.policy[field] = True
        self.turn = self.fresh()
        self.records[1] = replace(self.records[1], state="unavailable")
        self.assertNotEqual((await self.go(dim=True))["status"], "ok")
        self.assertFalse(self.calls)

    async def test_busy_changed_group_muted_and_volume_limit(self):
        for state in ("paused", "buffering", "playing", "unavailable"):
            self.player.state = state
            self.turn = self.fresh()
            self.assertNotEqual((await self.go(if_idle=True))["status"], "ok")
        self.player.state = "idle"
        for kw in (
            dict(group_members=[self.eid, "extra"]),
            dict(is_volume_muted=True),
            dict(volume_level=0.62),
            dict(restored=True),
        ):
            attrs = dict(self.attrs)
            self.attrs.update(kw)
            self.turn = self.fresh()
            self.assertNotEqual((await self.go(volume=22))["status"], "ok", kw)
            self.attrs.clear()
            self.attrs.update(attrs)
        for mods in (
            dict(volume=0),
            dict(volume=True),
            dict(volume=51),
            dict(dim=1),
            dict(if_idle=False),
            dict(station="Other"),
            dict(spotify="bad"),
            dict(action="pause"),
            dict(room="all"),
            dict(room="Elsewhere"),
        ):
            self.turn = self.fresh()
            self.assertNotEqual(
                (
                    await self.go(volume=18, **mods)
                    if "volume" not in mods
                    else await self.go(**mods)
                )["status"],
                "ok",
            )
        self.assertFalse(self.calls)

    async def test_recheck_before_audio_and_report_partial(self):
        self.after = lambda: self.attrs.update(group_members=[self.eid, "another"])
        r = await self.go(volume=18, dim=True)
        self.assertEqual(self.calls, ["volume_set"])
        self.assertEqual(r["status"], "partial", r)
        self.assertFalse(self.turn.suppress_listening)
        self.assertFalse(self.house.busy)

    async def test_ambiguous_volume_receipt_does_not_start_music(self):
        self.lost = True
        r = await self.go(volume=18)
        self.assertEqual(self.calls, ["volume_set"])
        self.assertNotEqual(r["status"], "ok")

    async def test_failed_playback_and_changed_lighting_are_never_replayed(self):
        self.played = False
        result = await self.go(dim=True)
        self.assertNotEqual(result["status"], "ok")
        self.assertEqual(self.calls, ["play_media"])
        self.assertFalse(self.turn.suppress_listening)
        self.played = True
        self.turn = self.fresh()

        def change():
            p = self.records[1]
            self.records[1] = replace(p, attrs=dict(p.attrs, level=48))

        self.after = change
        result = await self.go(dim=True)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(self.calls, ["play_media", "play_media"])
        self.assertTrue(self.turn.suppress_listening)

    async def test_conflicting_room_and_scene_guard(self):
        with self.house.reserve([], scene=True):
            result = await self.go(dim=True)
            self.assertEqual(result["status"], "busy", result)
        self.turn = self.fresh()
        self.turn.origin = ("example", "somewhere", "Fixture A")
        self.assertNotEqual((await self.go(volume=18))["status"], "ok")
        self.assertFalse(self.calls)

    async def test_no_resolved_queue_or_empty_after_redirection(self):
        result = await self.turn.call("music", dict(action="play", dim=True))
        self.assertEqual(result.get("status"), "empty")
        self.assertFalse(self.calls)
        self.turn = self.fresh()
        self.player.state = "paused"
        self.attrs.update(queue_size=3, media_content_id="sample")
        result = await self.turn.call("music", dict(action="play", dim=True))
        self.assertEqual(result.get("status"), "ok", result)
        self.assertEqual(self.calls, ["media_play", "turn_on"])


class Instructions(unittest.IsolatedAsyncioTestCase):
    def tools(self, words):
        t = av.Session.tools(self, words, enable=False)
        t.enable_programs(media=True)
        t._exchange = AsyncMock(return_value=dict(status="ok"))
        return t

    async def test_combined_play_retains_every_modifier(self):
        for words, extra in (
            ("Dim the lights and start my music.", dict(dim=True)),
            ("Play my music at volume 18.", dict(volume=18)),
            (
                "Play music in the kitchen at volume eighteen.",
                dict(volume=18, room="Kitchen"),
            ),
            ("Play music only if it won't interrupt anyone else.", dict(if_idle=True)),
            ("If the speaker is free, play some music.", dict(if_idle=True)),
        ):
            t = self.tools(words)
            args = dict(action="play", **extra)
            r = await t.invoke("music", args)
            self.assertEqual(r.get("status"), "ok", (words, r))
            self.assertEqual(t._exchange.await_args.args[1], args)

    async def test_disallowed_timing_or_missing_music_cannot_reduce_to_one_write(self):
        for words in (
            "When the movie ends start some music.",
            "After dinner play my music.",
            "If the room is empty, play jazz.",
            "Play music only if I'm alone.",
        ):
            t = self.tools(words)
            await t.invoke("music", dict(action="play"))
            t._exchange.assert_not_awaited()
        t = self.tools("Dim the lights and start some music.")
        await t.invoke(
            "home_control",
            dict(steps=[dict(kind="light", action="set", room="here", value=15)]),
        )
        t._exchange.assert_not_awaited()

    async def test_resolved_catalog_or_no_write(self):
        for found in (None, (SONG, "Example")):
            t = av.Session.tools(
                self,
                "Play the album Kind of Blue in the kitchen at volume eighteen.",
                enable=False,
            )
            t.catalog = NS(find=AsyncMock(return_value=found))
            from live_tools import music_tool

            t.specs = [
                music_tool(True, True) if s["name"] == "music" else s for s in t.specs
            ]
            t.enable_programs(media=True)
            t._exchange = AsyncMock(return_value={"status": "ok"})
            result = await t.invoke(
                "music",
                dict(
                    action="play",
                    query="Kind of Blue",
                    kind="album",
                    room="Kitchen",
                    volume=18,
                ),
            )
            self.assertEqual(t.catalog.find.await_count, 1)
            if found:
                self.assertEqual(
                    t._exchange.await_args.args[1],
                    dict(START, room="Kitchen", volume=18),
                )
            else:
                self.assertEqual(result.get("status"), "not_found", result)
                t._exchange.assert_not_awaited()

    def test_title_words_are_not_automation_modifiers(self):
        from room_program import music_modifiers

        for title in (
            "In Rainbows",
            "Songs in the Key of Life",
            "When We All Fall Asleep, Where Do We Go?",
            "The Sound of Silence",
            "Lights",
            "If",
        ):
            start = dict(action="play", query=title, kind="album", volume=18)
            phrase = f"Play the album {title} at volume eighteen."
            self.assertTrue(music_modifiers(phrase, start), title)
            self.assertTrue(
                music_modifiers(
                    f"Play the album {title} in the kitchen at volume 18.",
                    dict(start, room="Kitchen"),
                ),
                title,
            )
            self.assertFalse(
                music_modifiers(
                    f"Play the album {title} in the kitchen at volume 18.", start
                ),
                title,
            )
            self.assertFalse(
                music_modifiers(
                    f"Play the album {title} at volume 18 only if I'm alone.", start
                ),
                title,
            )
            self.assertFalse(
                music_modifiers(
                    f"Play the album {title} at volume 18 and dim the lights.", start
                ),
                title,
            )
            self.assertFalse(music_modifiers(phrase, dict(start, volume=19)), title)
        self.assertFalse(
            music_modifiers(
                "Play the album In Rainbows at volume 18 only if I'm alone.",
                dict(
                    action="play",
                    query="In Rainbows at volume 18 only if I'm alone",
                    kind="album",
                ),
            )
        )

    async def test_no_lossy_or_unrequested_modifier(self):
        for words, extra in (
            ("Dim the lights and play music.", {}),
            ("Play music only if it won’t interrupt anyone else.", {}),
            ("Play music at volume 18.", dict(volume=19)),
            ("Play music at volume 18.", {}),
            ("Play the music.", dict(volume=18)),
            ("Don't play music at volume 18.", dict(volume=18)),
            ("Don't dim the lights and start my music.", dict(dim=True)),
            ("Play music in the kitchen at volume 18.", dict(volume=18)),
            ("Play music in here at volume 18.", dict(volume=18, room="Office")),
            ("Play music in here at volume 18 later.", dict(volume=18)),
            ("Play this album at volume 18.", dict(volume=18)),
            ("Play music at volume 18 then raise the shades.", dict(volume=18)),
            ("Play music, and set the TV volume to 18.", dict(volume=18)),
            ("Dim the lights to 15 and play my music.", dict(dim=True)),
            ("When I arrive dim the lights and play music.", dict(dim=True)),
            ("If I'm alone, play music.", dict(if_idle=True)),
        ):
            t = self.tools(words)
            await t.invoke("music", dict(action="play", **extra))
            t._exchange.assert_not_awaited()
