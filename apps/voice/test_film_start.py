"""Named film and cold player lifecycle with synthetic media."""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch
import test_movie_night as movie
import test_video as catalog
from fixture_house import cinema, video
import home_tools

TITLE = catalog.TITLE
WORDS = "Set up movie night and play The Snow Clock on Netflix."
PLAN = dict(action="start", title=TITLE, app="Netflix")


class NamedMovie(unittest.IsolatedAsyncioTestCase):
    setUpRoom = movie.Movie.setUpRoom
    turn = movie.Movie.turn
    use_start = movie.Movie.use_start
    pause = movie.Movie.pause
    relative_setup = movie.Movie.relative_setup
    receiver = movie.Movie.receiver
    control = movie.Movie.control
    ready = movie.Movie.ready
    level = movie.Movie.level
    point_level = movie.Movie.point_level
    finish = movie.Movie.finish
    status_read = movie.Movie.status_read
    ask = movie.Movie.ask

    def setUp(self):
        movie.Movie.setUp(self)
        self.use_start()
        self.house.policy["video_enabled"] = True
        self.catalog = catalog.VideoCatalog.configured(
            "synthetic", {"video_enabled": True, "catalog_model": "offline"}
        )
        self.fetch = self.enterContext(
            patch(
                "video_catalog.fetch",
                return_value=catalog.response(catalog.row(catalog.NET)),
            )
        )
        self.player.state = "off"
        self.behavior = "play"
        self.enterContext(patch.object(video, "TITLE_INTERVAL", 0.002, create=True))
        self.enterContext(patch.object(cinema, "POLL", 0.005))

    async def send(self, domain, service, args, **kwargs):
        if service != "play_media":
            return await movie.Movie.send(self, domain, service, args, **kwargs)
        self.events.append("play_media")
        if self.behavior == "raise":
            raise TimeoutError
        self.assertEqual(args["media_content_type"], "url")
        self.assertEqual(args["media_content_id"], catalog.NET)
        self.player.attributes["app_name"] = "Netflix"
        if self.behavior == "details":
            return
        self.player.state = "playing"
        self.player.attributes.update(media_title=TITLE, media_year=1996)
        if self.behavior == "different":
            self.player.attributes["media_title"] = "Another movie"
        if self.behavior == "manual":
            self.level(0, 73)

    async def request(self, words=WORDS, args=None, *, video_on=True):
        def configure(t):
            if video_on:
                t.video = self.catalog
                t.specs.append(home_tools.VIDEO)
                t.enable_film()

        return await self.ask(
            words, PLAN if args is None else args, configure=configure
        )

    async def test_one_catalog_then_one_warmup_then_one_title(self):
        result = await self.request()
        self.assertEqual(result["status"], "sent", result)
        self.assertNotIn("path", str(result))
        proof = await self.finish()
        self.assertEqual(proof["phase"], "ready", proof)
        self.assertEqual(proof["playback"], "playing")
        self.assertTrue(proof.get("title_matches"), proof)
        self.assertEqual(
            self.events, ["view-start apple_tv off", "play_media", "volume", "turn_on"]
        )
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.point_level(), 15)
        await self.request()
        self.assertEqual(self.events.count("play_media"), 1)
        self.player.attributes["media_title"] = "Unrelated"
        proof = await self.status_read()
        self.assertFalse(proof.get("title_matches"), proof)

    async def test_only_paid_or_unknown_listing_leaves_whole_room_untouched(self):
        self.player.attributes["source_list"].append("TV")
        for offer, status in (
            ("rental_only", "paid_only"),
            ("purchase_only", "paid_only"),
            ("uncertain", "offer_unconfirmed"),
        ):
            self.fetch.return_value = catalog.response(
                catalog.row(catalog.APPLE, offer=offer)
            )
            self.catalog.cache.clear()
            result = await self.request(
                "Set up movie night and play The Snow Clock.",
                dict(action="start", title=TITLE),
            )
            self.assertEqual(result["status"], status, result)
            self.assertFalse(result["dispatched"])
            self.assertFalse(self.events)

    async def test_streaming_fallback_resolves_before_room_warmup(self):
        self.player.attributes["source_list"].append("TV")
        self.fetch.return_value = catalog.response(
            catalog.row(catalog.APPLE, offer="rent_or_buy_only"),
            catalog.row(catalog.NET),
        )
        result = await self.request(
            "Set up movie night and play The Snow Clock.",
            dict(action="start", title=TITLE),
        )
        self.assertEqual(result["status"], "sent", result)
        proof = await self.finish()
        self.assertEqual(proof.get("playback"), "playing", proof)
        self.assertTrue(proof.get("title_matches"), proof)
        self.assertEqual(self.events.count("play_media"), 1)

    async def test_unresolved_never_touches_the_room(self):
        for response in (
            catalog.response(),
            catalog.response(
                catalog.row(catalog.NET, year=1980),
                catalog.row("https://www.netflix.com/title/87654321"),
            ),
            catalog.response(catalog.row(catalog.NET), cited=["https://example.org"]),
        ):
            self.fetch.return_value = response
            self.catalog.cache.clear()
            got = await self.request()
            self.assertNotIn(got["status"], ("sent", "ok"))
        self.assertFalse(self.events)

    async def test_explicit_setup_title_provider_year_and_permissions(self):
        for words, args in (
            ("Play The Snow Clock on Netflix.", PLAN),
            ("Set up movie night and play a movie.", PLAN),
            ("Don't set up movie night and play The Snow Clock on Netflix.", PLAN),
            ("Set up movie night and play The Snow Clock on Hulu.", PLAN),
            ("Set up movie night and play The Snow Clock tomorrow.", PLAN),
            (
                "Set up movie night and play The Snow Clock on Netflix in the other room.",
                PLAN,
            ),
            ("Set up movie night and rent The Snow Clock.", PLAN),
            ("Play The Snow Clock and turn the lights off.", PLAN),
            (WORDS, dict(PLAN, title="Other")),
            (WORDS, dict(PLAN, year=1996)),
            (WORDS, dict(PLAN, volume=61)),
            (WORDS, dict(PLAN, path="irrelevant")),
        ):
            result = await self.request(words, args)
            self.assertNotIn(result["status"], ("sent", "ok"), (words, result))
        result = await self.request(video_on=False)
        self.assertNotIn(result["status"], ("sent", "ok"))
        self.assertFalse(self.events)
        self.fetch.assert_not_called()

    async def test_details_no_play_or_retry(self):
        self.behavior = "details"
        self.assertEqual((await self.request())["status"], "sent")
        result = await self.finish()
        self.assertEqual(result["phase"], "stopped", result)
        self.assertEqual(result["stage"], "title")
        self.assertNotIn("title", result["confirmed"])
        self.assertEqual(self.events, ["view-start apple_tv off", "play_media"])
        self.assertEqual(self.point_level(), 44)

    async def test_playing_content_cannot_be_replaced(self):
        self.player.state = "playing"
        self.player.attributes.update(app_name="Netflix", media_title="Other")
        result = await self.request()
        self.assertNotIn(result["status"], ("sent", "ok"), result)
        self.assertFalse(self.events)

    async def test_manual_light_change_stops_dependent_work(self):
        self.behavior = "manual"
        self.assertEqual((await self.request())["status"], "sent")
        result = await self.finish()
        self.assertEqual(result["phase"], "stopped")
        self.assertEqual(self.events, ["view-start apple_tv off", "play_media"])
        self.assertEqual(self.point_level(), 73)

    async def test_command_words_in_title_belong_to_the_film_only(self):
        for name in (
            "Before Sunrise",
            "After Hours",
            "When Harry Met Sally",
            "Don't Look Up",
            "Singin' in the Rain",
            "The Day After Tomorrow",
            "Never Say Never Again",
            "Now You See Me",
        ):
            for fmt in (
                "Set up movie night and play {} on Netflix.",
                "Play {} on Netflix and get everything ready for a movie.",
            ):
                words = fmt.format(name)
                args = dict(PLAN, title=name)
                self.assertEqual(
                    home_tools.bind_movie(words, "Theater", args), args, words
                )
                for bad in (
                    "Don’t " + words,
                    "After dinner, " + words,
                    "Only if it is free, " + words,
                    words + " unless the children are here",
                    words + " tomorrow",
                    words + " before dinner",
                    words + " and purchase it",
                ):
                    self.assertIsNone(home_tools.bind_movie(bad, "Theater", args), bad)

    async def test_talk_like_a_person(self):
        for words in (
            "Movie night, play The Snow Clock on Netflix.",
            "It’s movie night. Play The Snow Clock on Netflix.",
            "Get the room ready for a movie and play The Snow Clock on Netflix.",
            "I want to watch The Snow Clock on Netflix. Set up the projector and get everything ready for the movie.",
            "Play The Snow Clock on Netflix and get everything ready for a movie.",
        ):
            self.assertEqual(home_tools.bind_movie(words, "Theater", PLAN), PLAN, words)
        self.assertEqual(
            home_tools.bind_movie(
                "Set up movie night and play The Snow Clock from 1996 on Netflix at volume 58.",
                "Theater",
                dict(PLAN, volume=58, year=1996),
            ),
            dict(PLAN, volume=58, year=1996),
        )
        self.assertIsNone(home_tools.bind_movie(WORDS, "Theater", {"action": "start"}))
        self.assertIsNone(
            home_tools.bind_movie(
                "Set up movie night and play The Snow Clock on Netflix at volume 58.",
                "Theater",
                PLAN,
            )
        )
        self.assertIsNone(
            home_tools.bind_movie(
                "Set up movie night and play The Snow Clock from 1996 on Netflix.",
                "Theater",
                PLAN,
            )
        )
        for s in (
            "Do not ",
            "When ",
            "Maybe ",
            "If ",
            "After ",
            "What if ",
            "Would you recommend ",
        ):
            self.assertIsNone(home_tools.bind_movie(s + WORDS, "Theater", PLAN))

    def available(self, t):
        t.video = self.catalog
        t.specs.append(home_tools.VIDEO)
        t.enable_film()

    async def test_convert_local_title_only_when_all_slots_bound(self):
        player = dict(action="play_title", query=TITLE, app="Netflix", room="here")
        for name, args in (
            ("video", dict(player, room="Guest Room")),
            ("video", dict(player, year=1996)),
            ("video", dict(player, app="Hulu")),
            ("television", dict(action="open_app", room="here", app="Netflix")),
            ("viewing_session", dict(action="start", source="apple_tv")),
            (
                "home_control",
                dict(steps=[dict(kind="light", action="off", room="here")]),
            ),
        ):
            result = await self.ask(
                WORDS,
                calls=[movie.proposal(name, args, "film")],
                configure=self.available,
            )
            self.assertNotIn(result[0]["status"], ("sent", "ok"), (name, args, result))
        self.fetch.assert_not_called()
        self.assertEqual(self.events, [])
        r = await self.ask(
            WORDS,
            calls=[movie.proposal("video", player, "film")],
            configure=self.available,
        )
        self.assertEqual(r[0]["status"], "sent", r)
        self.assertEqual((await self.finish())["phase"], "ready")
        self.assertEqual(self.events.count("play_media"), 1)

    async def test_high_volume_does_not_autoplay(self):
        self.ticks = 128
        await self.request()
        proof = await self.finish()
        self.assertEqual(proof["phase"], "stopped", proof)
        self.assertNotIn("play_media", self.events)
        self.assertEqual(self.point_level(), 44)

    async def test_missing_cached_apps_never_starts_room(self):
        self.player.attributes.pop("source_list")
        got = await self.request()
        self.assertNotIn(got.get("status"), ("ok", "sent"))
        self.assertFalse(self.events)
        self.fetch.assert_not_called()

    async def test_manual_pause_same_title_and_year(self):
        await self.request()
        self.assertEqual((await self.finish())["phase"], "ready")
        self.player.attributes.pop("media_year")
        proof = await self.status_read()
        self.assertTrue(proof.get("title_matches"))
        self.assertFalse(proof["year_verified"])
        self.player.attributes["media_year"] = 1991
        self.assertFalse((await self.status_read())["title_matches"])
        self.player.attributes["media_year"] = 1996
        self.player.state = "paused"
        proof = await self.status_read()
        self.assertTrue(proof.get("adjusted"))
        self.assertEqual(self.events.count("play_media"), 1)
        self.assertNotIn("media_play", self.events)

    async def test_changed_same_app_content_never_pauses(self):
        await self.request()
        self.assertEqual((await self.finish())["phase"], "ready")
        self.player.attributes.update(media_title="Another movie")
        before = list(self.events)
        result = await self.ask("Take a movie break.", dict(action="break"))
        self.assertNotIn(result.get("status"), ("sent", "ok"), result)
        self.assertEqual(self.events, before)

    async def test_wrong_title_never_darkens(self):
        self.behavior = "different"
        await self.request()
        proof = await self.finish()
        self.assertEqual(proof["phase"], "stopped", proof)
        self.assertEqual(self.events, ["view-start apple_tv off", "play_media"])

    async def test_old_same_title_pause_is_not_a_new_request_to_resume(self):
        player = NS(
            state="paused",
            attributes=dict(
                source_list=["Netflix"],
                app_name="Netflix",
                media_title=TITLE,
                media_year=1996,
            ),
        )
        services = NS(has_service=lambda *a: True, async_call=AsyncMock())
        house = NS(
            hass=NS(services=services, states={"player": player}), verify=lambda: None
        )

        async def delay(s):
            house.hass.states["player"] = NS(
                state="paused", attributes=dict(player.attributes)
            )

        with patch.object(video.asyncio, "sleep", new=delay):
            r = await video.launch(
                house,
                "player",
                dict(title=TITLE, year=1996, app="Netflix", path="title/12345678"),
                None,
                lambda: None,
            )
        self.assertIsNone(r["playing"])
        self.assertEqual(services.async_call.await_count, 1)

    async def test_leaving_app_ends_title_wait(self):
        player = NS(
            state="idle", attributes=dict(source_list=["Netflix"], app_name="Home")
        )
        services = NS(has_service=lambda *a: True, async_call=AsyncMock())
        house = NS(
            hass=NS(services=services, states={"player": player}), verify=lambda: None
        )
        visits = iter(["Netflix", "Hulu", "Netflix"])

        async def delay(s):
            here = next(visits)
            player.attributes.update(app_name=here)

        with patch.object(video.asyncio, "sleep", new=delay):
            r = await video.launch(
                house,
                "player",
                dict(title=TITLE, year=1996, app="Netflix", path="title/12345678"),
                None,
                lambda: None,
            )
        self.assertIsNone(r["playing"])
        self.assertEqual(services.async_call.await_count, 1)
        self.assertEqual(next(visits), "Netflix")


class Playback(unittest.IsolatedAsyncioTestCase):
    async def test_late_state_is_observed_once(self):
        player = NS(
            state="idle", attributes=dict(source_list=["Netflix"], app_name="Home")
        )
        services = NS(has_service=lambda *a: True, async_call=AsyncMock())
        house = NS(
            hass=NS(services=services, states={"player": player}), verify=lambda: None
        )
        count = 0

        async def delay(s):
            nonlocal count
            count += 1
            if count == 30:
                player.state = "playing"
                player.attributes.update(
                    app_name="Netflix", media_title=TITLE, media_year=1996
                )

        with patch.object(video.asyncio, "sleep", new=delay):
            r = await video.launch(
                house,
                "player",
                dict(title=TITLE, year=1996, app="Netflix", path="title/12345678"),
                None,
                lambda: None,
            )
        self.assertTrue(r["playing"])
        self.assertEqual(services.async_call.await_count, 1)
