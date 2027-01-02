"""Commissioned watch goals. Synthetic users, listings and paired devices."""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock
import time
import home_tools
import test_effect_review as review
import test_film_start as films
import test_video as catalog
import video_catalog
from fixture_house import cinema, video

ARGS = dict(action="play_title", query=catalog.TITLE)
URL = "https://www.peacocktv.com/stream-tv/the-snow-clock"


class Watch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.room = films.NamedMovie()
        self.addCleanup(self.room.doCleanups)
        self.room.setUp()

    async def request(self):
        def configure(t):
            t.video = self.room.catalog
            t.specs.append(home_tools.VIDEO)
            t.enable_film()
            t.watch = True
            t.enable_effect_review(AsyncMock(return_value="MATCH"))

        (result,) = await self.room.ask(
            "Let's watch The Snow Clock.",
            calls=[review.proposal("video", ARGS)],
            configure=configure,
        )
        return result

    async def test_cold_no_presets(self):
        room = self.room
        result = await self.request()
        self.assertEqual(result["status"], "sent", result)
        self.assertEqual(room.bridge.movie_ack, "Getting it ready.")
        proof = await room.finish()
        self.assertTrue(proof.get("title_matches"), proof)
        self.assertEqual(proof["playback"], "playing")
        self.assertNotIn("dim", proof)
        self.assertEqual(proof["volume"], 51)
        await self.request()
        self.assertEqual(room.events, ["view-start apple_tv off", "play_media"])

    async def test_no_paid_start(self):
        self.room.fetch.return_value = catalog.response(
            catalog.row(catalog.NET, offer="rental_only")
        )
        self.assertEqual((await self.request())["status"], "paid_only")
        self.assertFalse(self.room.events)

    async def test_leave_active_content(self):
        self.room.player.state = "playing"
        self.room.player.attributes.update(media_title="A different film")
        result = await self.request()
        self.assertNotEqual(result["status"], "sent")
        self.assertFalse(self.room.events)

    def test_adapter_bounds(self):
        self.assertEqual(video_catalog.ROUTES, video.ROUTES)
        for bad in [False, None, 1, True]:
            with self.assertRaises(cinema.Refusal):
                cinema.options(
                    dict(action="start", app="Netflix", volume=40, _watch=bad)
                )
        episode = "watch-online/tv/show/123456789012/seasons/2/episodes/clock-episode-7/01234567-0123-0123-0123-0123456789ab"
        for path in [episode, "stream-tv/show", "watch-online/tv/show/123456789012"]:
            url = "https://www.peacocktv.com/" + path
            self.assertEqual(video.destination(*video_catalog.route(url)), url)
            self.assertIsNone(video_catalog.route(url + "/buy"))
        player = self.room.player
        player.state = "playing"
        player.attributes.update(
            app_name="Peacock",
            media_series_title="Show",
            media_season=2,
            media_episode=6,
        )
        self.assertFalse(video.exact(player, "Peacock", "Show", 2001, episode))
        player.attributes["media_episode"] = 7
        self.assertTrue(video.exact(player, "Peacock", "Show", 2001, episode))

    async def test_prefer_installed_native(self):
        cat = self.room.catalog
        self.room.fetch.return_value = catalog.response(
            catalog.row(catalog.APPLE), catalog.row(URL)
        )
        calls = []

        async def fake(name, args, mode):
            if args["action"] == "video_apps":
                return dict(status="ok", apps=["Apple TV", "Peacock"])
            calls.append(args["app"])
            return dict(status="unconfirmed")

        for opts in [{}, {"app": "Apple TV"}, {"app": "Netflix"}]:
            await cat.perform(dict(ARGS, room="here", **opts), fake, None, watch=True)
        self.assertEqual(calls, ["Peacock", "Apple TV"])

    async def test_episode_cannot_displace_series(self):
        cat = self.room.catalog
        episode = "https://www.peacocktv.com/watch-online/tv/the-snow-clock/123456789012/seasons/2/episodes/clock-episode-7/01234567-0123-0123-0123-0123456789ab"
        calls = []

        async def fake(name, args, mode):
            if args["action"] == "video_apps":
                return dict(status="ok", apps=["Peacock"])
            calls.append(args["path"])
            return dict(status="unconfirmed")

        for links in [(episode, URL), (URL, episode), (episode,)]:
            cat.cache.clear()
            self.room.fetch.return_value = catalog.response(
                *(catalog.row(link) for link in links)
            )
            await cat.perform(dict(ARGS, room="here"), fake, None, watch=True)
        self.assertEqual(calls, ["stream-tv/the-snow-clock"] * 2)

    async def test_context_bound_to_one_question(self):
        tools, _ = review.make("DENY", "Peacock.")
        tools.watch = True
        trace = tools.turn.trace
        trace.data.update(session="a", voice_area=tools.area, followup=True)
        p = NS(
            start=time.monotonic(),
            data=dict(
                session="a",
                voice_area=tools.area,
                outcome="answer_written",
                user=dict(
                    state="complete",
                    text="Let's watch The Snow Clock.",
                    source="realtime",
                ),
                assistant=[dict(state="complete", text="Which app?")],
                calls=[],
            ),
        )
        tools.turn.session = NS(dialog=NS(recent=[p, trace]))
        for changes in [
            {},
            dict(session="b"),
            dict(voice_area="Another"),
            dict(calls=[{"name": "example"}]),
            dict(outcome="ignored_followup"),
        ]:
            data = p.data
            p.data = dict(data, **changes)
            tools.effect_reviewed = False
            tools.used = False
            tools.effect_review.reset_mock()
            await review.submit(
                tools, review.proposal("video", dict(ARGS, app="Peacock"))
            )
            payload = tools.effect_review.await_args.args[0]
            self.assertEqual("previous_exchange" in payload, not changes)
            p.data = data
        tools._exchange.assert_not_awaited()
