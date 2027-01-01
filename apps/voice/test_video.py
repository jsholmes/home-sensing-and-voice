"""Synthetic catalog -> paired bridge -> HA adapter. Never connect to a player."""

import json
import sys
import types
import unittest
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import home_tools
from live_tools import Tools
from video_catalog import HOSTS, VideoCatalog, route

# Only import adapter code in an isolated namespace without bootstrapping HA.
pkg = types.ModuleType("video_fixture")
pkg.__path__ = [
    str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
]
sys.modules["video_fixture"] = pkg
video = import_module("video_fixture.video")
Refusal = import_module("video_fixture.home_model").Refusal
runtime = import_module("video_fixture.home_runtime")
House, HouseholdTurn, is_write = runtime.House, runtime.HouseholdTurn, runtime.is_write

APPLE = "https://tv.apple.com/us/movie/the-snow-clock/umc.cmc.1234567890abcd"
NET = "https://www.netflix.com/title/12345678"
TITLE = "The Snow Clock"
ASK = {"action": "play_title", "room": "Den", "query": TITLE}


def row(url, title=TITLE, year=1996, offer="streaming_option"):
    return {"url": url, "title": title, "year": year, "offer": offer}


def response(*rows, cited=None):
    urls = [item["url"] for item in rows] if cited is None else cited
    return {
        "status": "completed",
        "output": [
            {
                "type": "web_search_call",
                "status": "completed",
                "action": {"sources": [{"url": u} for u in urls]},
            },
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": json.dumps({"matches": list(rows)})}
                ],
            },
        ],
    }


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    def test_off_by_default(self):
        self.assertIsNone(
            VideoCatalog.configured("unused", {"catalog_model": "example"})
        )
        self.assertIsNone(VideoCatalog.configured("unused", {"video_enabled": True}))
        for args in (
            {"native": False, "playback": True},
            {"native": True, "playback": False},
        ):
            tools = Tools(None, None, None, catalog=None, video=object(), **args)
            self.assertNotIn("video", [s["name"] for s in tools.specs])

    def test_hbo_alias_and_public_titles(self):
        from video_catalog import provider

        self.assertEqual(provider("HBO"), "HBO Max")
        path = "show/01234567-0123-0123-0123-0123456789ab"
        app, found = route("https://www.hbomax.com/" + path)
        self.assertEqual(
            video.destination(app, found), "https://play.hbomax.com/" + path
        )
        for url in (
            "https://www.hbomax.com/settings/profile",
            "https://www.hbomax.com.evil/" + path,
            "https://www.hbomax.com/show/abc",
        ):
            self.assertIsNone(route(url))

    def test_destinations(self):
        uuid = "00000000-0000-0000-0000-000000000000"
        urls = [
            APPLE,
            NET,
            "https://www.disneyplus.com/browse/entity-" + uuid,
            "https://www.hulu.com/movie/sample-" + uuid,
            "https://play.hbomax.com/show/" + uuid,
            "https://www.amazon.com/gp/video/detail/B012345678",
            "https://www.paramountplus.com/shows/sample",
            "https://www.peacocktv.com/watch/asset/movies/sample/" + uuid,
            "https://www.youtube.com/watch?v=1234567890a",
        ]
        self.assertEqual({route(u)[0] for u in urls}, set(HOSTS))
        for url in urls:
            got = video.destination(*route(url))
            self.assertEqual(
                got, url if "youtube" not in url else "youtube://watch/1234567890a"
            )
        self.assertEqual(video.destination(*route(APPLE + "?at=abc#header")), APPLE)
        for bad in [
            "title/12345678?buy",
            "title/12345678/../billing",
            "title/%2F",
            "login/foo",
            NET,
            "title/12345678\n",
        ]:
            with self.assertRaises(Refusal):
                video.destination("Netflix", bad)
        for bad in [
            "https://www.netflix.com@bad.example/title/12345678",
            "https://www.netflix.com.evil/title/12345678",
            "http://www.netflix.com/title/12345678",
            "https://tv.apple.com/us/checkout/sample/umc.cmc.1234567890abcd",
        ]:
            self.assertIsNone(route(bad))

    def setUp(self):
        self.catalog = VideoCatalog.configured(
            "unused", {"video_enabled": True, "catalog_model": "offline"}
        )
        self.fetch = self.enterContext(
            patch("video_catalog.fetch", return_value=response(row(NET), row(APPLE)))
        )
        self.states = {
            "media_player.tv": NS(
                state="playing",
                attributes={
                    "source_list": ["TV", "Netflix", "Search"],
                    "app_name": "Netflix",
                    "media_title": "Different Title",
                },
            ),
            "remote.tv": NS(state="on", attributes={}),
            "binary_sensor.keyboard": NS(state="off", attributes={}),
        }
        self.commands = []
        self.simulation = "playing"

        async def service(domain, name, data, **kwargs):
            self.commands.append((domain, name, data))
            if name == "play_media" and self.simulation != "stale":
                app = "Netflix" if "netflix" in data["media_content_id"] else "Apple TV"
                self.states["media_player.tv"] = NS(
                    state=self.simulation,
                    attributes={
                        "app_name": app,
                        "media_title": TITLE if self.simulation != "idle" else None,
                        "media_year": 1996,
                        "source_list": ["TV", "Netflix", "Search"],
                    },
                )
            if name == "media_play":
                self.states["media_player.tv"].state = "playing"
            if name == "select_source":
                self.states["media_player.tv"].attributes["app_name"] = self.simulation
                self.states["binary_sensor.keyboard"].state = "on"

        self.policy = {
            "device_id": "fixture",
            "room": "Den",
            "apple_tvs": {"Den": "dev"},
            "playback": True,
            "video_enabled": True,
        }
        self.house = House(
            NS(
                states=self.states,
                services=NS(has_service=lambda *a: True, async_call=service),
            ),
            self.policy,
            lambda: None,
        )
        self.enterContext(
            patch(
                "video_fixture.television.entities",
                return_value=("media_player.tv", "remote.tv"),
            )
        )
        self.enterContext(
            patch(
                "video_fixture.home_runtime.Assist",
                return_value=NS(context=NS(context=None)),
            )
        )
        self.enterContext(
            patch(
                "video_fixture.video.keyboard",
                return_value=("entry", "binary_sensor.keyboard"),
            )
        )
        self.enterContext(patch("video_fixture.video.asyncio.sleep", new=AsyncMock()))
        self.new_turn()

    def new_turn(self):
        self.turn = HouseholdTurn(
            self.house, NS(suppress_listening=False), None, lambda: None
        )
        self.tools = Tools(
            None, None, NS(trace=None), True, None, native=True, video=self.catalog
        )

        async def exchange(name, args, mode):
            self.tools.sequence += 1
            return await self.turn.call(name, args)

        self.tools._exchange = AsyncMock(side_effect=exchange)

    async def ask(self, **kw):
        return await self.tools.invoke("video", {**ASK, **kw})

    async def test_paid_only_links_never_start_an_app_or_use_a_remote(self):
        for reason in ("rental_only", "purchase_only", "rent_or_buy_only"):
            self.catalog.cache.clear()
            self.fetch.return_value = response(row(APPLE, offer=reason))
            self.new_turn()
            got = await self.ask()
            self.assertEqual(got["status"], "paid_only", reason)
            self.assertFalse(got["dispatched"])
            self.assertNotIn("umc.cmc", json.dumps(got))
            self.assertFalse(self.commands)
        req = json.loads(self.fetch.call_args.args[0].data)
        schema = req["text"]["format"]["schema"]["properties"]["matches"]["items"]
        self.assertIn("offer", schema["required"])
        self.assertIn("rental_only", schema["properties"]["offer"]["enum"])

    async def test_unclear_missing_or_malformed_offer_cannot_launch(self):
        missing = row(APPLE)
        del missing["offer"]
        for data in [missing] + [
            row(APPLE, offer=x)
            for x in (
                "uncertain",
                "unavailable",
                "purchase",
                "listing_only",
                "rent",
                None,
                True,
                ["streaming_option"],
                {"play": True},
            )
        ]:
            self.catalog.cache.clear()
            self.fetch.return_value = response(data)
            self.new_turn()
            got = await self.ask()
            self.assertIn(
                got["status"], ("offer_unconfirmed", "not_found", "catalog_unavailable")
            )
            self.assertFalse(self.commands)

    async def test_paid_or_uncertain_preference_can_skip_to_installed_stream(self):
        for offer in ("rental_only", "purchase_only", "uncertain", "unavailable"):
            self.new_turn()
            self.commands.clear()
            self.catalog.cache.clear()
            self.states["media_player.tv"].attributes["media_title"] = "Different Title"
            self.fetch.return_value = response(row(APPLE, offer=offer), row(NET))
            got = await self.ask()
            self.assertTrue(got["playing"], got)
            self.assertEqual(got["selection"]["app"], "Netflix")
            self.assertEqual(
                [d["media_content_id"] for _, _, d in self.commands], [NET]
            )

    async def test_explicit_service_never_redirects_from_a_paid_page(self):
        self.fetch.return_value = response(row(APPLE, offer="purchase_only"), row(NET))
        got = await self.ask(app="Apple TV")
        self.assertEqual(got["status"], "paid_only")
        self.assertFalse(self.commands)

    async def test_contradictory_evidence_never_activates_the_disputed_path(self):
        for first, second in [
            ("streaming_option", "purchase_only"),
            ("rental_only", "streaming_option"),
        ]:
            self.new_turn()
            self.catalog.cache.clear()
            self.fetch.return_value = response(
                row(APPLE, offer=first), row(APPLE + "?x=1", offer=second)
            )
            got = await self.ask()
            self.assertEqual(got["status"], "offer_unconfirmed")
            self.assertFalse(self.commands)

    async def test_contradiction_across_year_or_title_rejects_same_link(self):
        for other in [
            row(NET, year=1972, offer="purchase_only"),
            row(NET, title="Another Title", offer="rental_only"),
        ]:
            self.new_turn()
            self.catalog.cache.clear()
            self.fetch.return_value = response(row(NET), other)
            got = await self.ask(year=1996)
            self.assertEqual(got["status"], "offer_unconfirmed", got)
            self.assertFalse(self.commands)

    async def test_paid_second_id_does_not_resolve_a_service_ambiguity(self):
        self.fetch.return_value = response(
            row(NET), row("https://www.netflix.com/title/87654321", offer="rental_only")
        )
        got = await self.ask()
        self.assertEqual(got["status"], "ambiguous")
        self.assertFalse(self.commands)

    async def test_uncited_free_alternative_cannot_replace_paid_only_result(self):
        self.fetch.return_value = response(
            row(APPLE, offer="purchase_only"), row(NET), cited=[APPLE]
        )
        self.assertEqual((await self.ask())["status"], "paid_only")
        self.assertFalse(self.commands)

    async def test_paid_remake_does_not_pick_a_different_movie(self):
        self.fetch.return_value = response(
            row(APPLE, year=1996, offer="rental_only"), row(NET, year=1981)
        )
        self.assertEqual((await self.ask())["status"], "ambiguous")
        self.assertFalse(self.commands)
        self.new_turn()
        self.assertEqual((await self.ask(year=1996))["status"], "paid_only")
        self.assertFalse(self.commands)

    async def test_discovery_no_paid_recommendation_or_alternative(self):
        self.fetch.return_value = response(
            row(APPLE, offer="rent_or_buy_only"), row(NET)
        )
        got = await self.tools.invoke("video", dict(action="find", query=TITLE))
        self.assertEqual([m["app"] for m in got["matches"]], ["Netflix"])
        self.assertFalse(self.commands)
        self.new_turn()
        self.simulation = "idle"
        got = await self.ask()
        self.assertEqual(got["alternatives"], [])
        self.assertEqual([d["media_content_id"] for _, _, d in self.commands], [NET])

    async def test_priority_and_verified_play(self):
        got = await self.ask()
        self.assertTrue(got["playing"])
        self.assertEqual(
            self.commands,
            [
                (
                    "media_player",
                    "play_media",
                    {
                        "entity_id": "media_player.tv",
                        "media_content_type": "url",
                        "media_content_id": APPLE,
                    },
                )
            ],
        )
        req = json.loads(self.fetch.call_args.args[0].data)
        self.assertEqual(json.loads(req["input"])["catalogs"], ["Apple TV", "Netflix"])
        self.assertNotIn("Den", req["input"])
        self.assertNotIn("umc.cmc", json.dumps(got))
        self.assertTrue(self.turn.suppress_listening)
        self.assertEqual(
            (await self.tools.invoke("television", {"action": "pause", "room": "Den"}))[
                "status"
            ],
            "blocked",
        )
        self.assertEqual(
            (await self.turn.call("music", {"action": "pause"}))["status"], "blocked"
        )

    async def test_fallback_and_named_service(self):
        self.fetch.return_value = response(row(NET))
        self.assertEqual((await self.ask())["selection"]["app"], "Netflix")
        self.assertEqual(self.commands[0][2]["media_content_id"], NET)
        self.new_turn()
        self.fetch.return_value = response(row(APPLE), row(NET))
        got = await self.ask(app="Netflix")
        self.assertTrue(got["already"])
        self.assertEqual(len(self.commands), 1)

    async def test_same_name_remake_and_year(self):
        self.fetch.return_value = response(row(NET, year=2012), row(APPLE))
        self.assertEqual((await self.ask())["status"], "ambiguous")
        self.assertFalse(self.commands)
        self.new_turn()
        self.assertEqual((await self.ask(year=1996))["selection"]["app"], "Apple TV")

    async def test_failed_lookup_never_writes(self):
        for reply in [
            response(row(APPLE), cited=[NET]),
            response(row(NET, "Unrelated")),
            response(),
            response(row(APPLE), row(APPLE + "2")),
            {"status": "incomplete"},
            {"status": "completed", "output": None},
        ]:
            self.new_turn()
            self.catalog.cache.clear()
            self.fetch.return_value = reply
            self.assertNotEqual((await self.ask())["status"], "ok")
        self.new_turn()
        self.catalog.cache.clear()
        self.fetch.side_effect = TimeoutError()
        self.assertEqual((await self.ask())["status"], "catalog_unavailable")
        self.assertFalse(self.commands)

    async def test_target_and_boundary(self):
        for kw in [
            {"room": "here"},
            {"room": "all"},
            {"room": "unknown"},
            {"app": "Hulu"},
            {"app": "other"},
            {"path": "title/12345678"},
            {"query": "https://example.invalid"},
            {"year": -2},
        ]:
            self.new_turn()
            self.assertNotEqual((await self.ask(**kw))["status"], "ok")
        self.new_turn()
        self.policy["video_enabled"] = False
        self.assertEqual((await self.ask())["status"], "not_configured")
        self.assertEqual(
            (
                await self.tools.invoke(
                    "television", {"action": "video_apps", "room": "Den"}
                )
            )["status"],
            "invalid",
        )
        self.fetch.assert_not_called()
        self.assertFalse(self.commands)

    async def test_discovery_then_one_verified_request(self):
        found = await self.tools.invoke(
            "video", {"action": "find", "query": "winter films", "app": "Netflix"}
        )
        self.assertEqual(found["status"], "ok")
        self.assertFalse(self.tools.used)
        result = await self.ask()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((await self.ask())["status"], "blocked")
        self.assertEqual([cmd[1] for cmd in self.commands], ["play_media"])

    async def test_discovery_read_only(self):
        self.assertFalse(home_tools.writes("video", {"action": "find"}))
        self.assertFalse(is_write("television", {"action": "video_apps"}))
        result = await self.tools.invoke(
            "video",
            {"action": "find", "query": "winter family comedies", "app": "Netflix"},
        )
        self.assertEqual(
            result["matches"],
            [
                {
                    "title": TITLE,
                    "year": 1996,
                    "offer": "streaming_option",
                    "app": "Netflix",
                }
            ],
        )
        self.assertFalse(self.tools.used)
        self.tools._exchange.assert_not_awaited()
        self.assertFalse(self.commands)

    async def test_no_blind_select_or_second_launch(self):
        for mode in ("idle", "stale"):
            self.new_turn()
            self.simulation = mode
            self.commands.clear()
            got = await self.ask()
            self.assertEqual(got["status"], "sent")
            self.assertFalse(got["playing"])
            self.assertEqual(got["alternatives"], ["Netflix"])
            self.assertEqual([cmd[1] for cmd in self.commands], ["play_media"])
        self.assertEqual(self.fetch.call_count, 1)

    async def test_verified_pause_only(self):
        self.simulation = "paused"
        self.assertTrue((await self.ask())["playing"])
        self.assertEqual(
            [cmd[1] for cmd in self.commands], ["play_media", "media_play"]
        )

    async def test_keyboard(self):
        self.simulation = "Search"
        self.assertEqual(
            (await self.ask(action="show_search"))["status"], "search_sent"
        )
        self.assertEqual(
            self.commands[-1],
            (
                "apple_tv",
                "set_keyboard_text",
                {"config_entry_id": "entry", "text": TITLE},
            ),
        )
        self.fetch.assert_not_called()

    async def test_keyboard_does_not_type_into_existing_or_wrong_field(self):
        self.states["binary_sensor.keyboard"].state = "on"
        self.assertEqual(
            (await self.ask(action="show_search"))["status"], "keyboard_busy"
        )
        self.assertFalse(self.commands)
        self.new_turn()
        self.states["binary_sensor.keyboard"].state = "off"
        self.simulation = "Netflix"
        self.assertEqual(
            (await self.ask(action="show_search"))["status"], "focus_unconfirmed"
        )
        self.assertEqual([cmd[1] for cmd in self.commands], ["select_source"])

    async def test_seen_filter_is_local_and_partial(self):
        self.assertTrue((await self.ask())["playing"])
        self.new_turn()
        self.catalog.seen = {"yesterday"}
        self.fetch.return_value = response(
            row(APPLE),
            row(NET, "Yesterday"),
            row("https://www.netflix.com/title/12345679", "Snowbound"),
        )
        result = await self.tools.invoke(
            "video", {"action": "find", "query": "holiday films", "unseen_only": True}
        )
        self.assertEqual([m["title"] for m in result["matches"]], ["Snowbound"])
        self.assertEqual(result["history"], "partial")
        self.assertNotIn(TITLE, json.loads(self.fetch.call_args.args[0].data)["input"])
        self.assertNotIn(
            "Yesterday", json.loads(self.fetch.call_args.args[0].data)["input"]
        )

    async def test_wrong_apple_slug_rejected(self):
        self.fetch.return_value = response(
            row(APPLE.replace("the-snow-clock", "different-movie"))
        )
        self.assertEqual((await self.ask())["status"], "not_found")
        self.assertFalse(self.commands)

    async def test_offline_or_missing_apps(self):
        self.states["media_player.tv"].attributes["source_list"] = []
        self.assertEqual((await self.ask())["status"], "catalog_unavailable")
        self.new_turn()
        self.states["remote.tv"].state = "off"
        self.assertEqual((await self.ask())["status"], "unavailable")
        self.assertFalse(self.commands)
        self.fetch.assert_not_called()

    async def test_changed_app_catalog_before_dispatch(self):
        def change(*args):
            self.states["media_player.tv"].attributes["source_list"] = ["Netflix"]
            return response(row(APPLE))

        self.fetch.side_effect = change
        self.assertEqual((await self.ask())["status"], "not_installed")
        self.assertFalse(self.commands)
