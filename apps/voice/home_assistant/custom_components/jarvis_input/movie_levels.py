"""Private movie volume defaults for a single verified speaker and playback route."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re

from . import television, viewing, video
from .home_model import Refusal


def require(test, message="invalid"):
    if not test:
        raise Refusal(message)


def digest(*values):
    return hashlib.sha256(
        json.dumps(values, separators=(",", ":")).encode()
    ).hexdigest()


def slot(app):
    # The selected app must also resolve uniquely in the live catalog.
    return digest(
        "hbo max" if video.matches("HBO Max", app) else television.app_key(app)
    )


def scope(turn, held):
    turn.check()
    house = turn.house
    house.verify()
    keys, _, route, version = held
    require(
        version == 3
        and house.policy.get("native_assist") is True
        and house.policy.get("follow_device_area") is True
        and house.policy.get("playback") is True
        and house.policy.get("lights") is True
        and turn.origin
        == (house.policy.get("device_id"), house.policy.get("satellite_id"), house.here)
        and all(isinstance(s, str) and s for s in turn.origin)
        and viewing.resources(turn) == held
        and set(keys) <= house.busy,
        "changed",
    )
    return digest(
        "movie-level-1", turn.origin, keys[:2], route.room, route.device, route.mac
    )


def validate(data):
    require(type(data) is dict and len(data) <= 64, "storage_unavailable")

    def valid(k):
        return type(k) is str and re.fullmatch("[a-f0-9]{64}", k)

    for key, apps in data.items():
        require(
            valid(key) and type(apps) is dict and len(apps) <= 64, "storage_unavailable"
        )
        for k, v in apps.items():
            require(valid(k) and type(v) is int and 1 <= v <= 65, "storage_unavailable")


def safe_label(app):
    return (
        type(app) is str
        and 0 < len(app) <= 48
        and app.strip() == app
        and all(c.isalnum() or c in " .+'-" for c in app)
        and television.app_key(app) not in ("", "appstore")
    )


def verify_level(value, route):
    require(type(value) is int and 1 <= value <= min(65, route.ceiling), "volume_limit")
    return value


class Preferences:
    def __init__(self, store):
        self.store = store
        self.lock = asyncio.Lock()
        self.entries = None

    async def load(self):
        if self.entries is None:
            try:
                data = await self.store.async_load()
            except Exception as exc:
                raise Refusal("storage_unavailable") from exc
            if data is None:
                data = {}
            validate(data)
            self.entries = data
        return self.entries

    async def read(self, turn, held, app):
        async with self.lock:
            data = await self.load()
            k = scope(turn, held)
            v = data.get(k, {}).get(slot(app))
            return None if v is None else verify_level(v, held[2])

    async def manage(self, turn, held, args):
        action = args.get("action")
        required = {
            "save": {"app", "level"},
            "status": {"app"},
            "forget": {"app"},
            "list": set(),
        }
        require(
            isinstance(action, str)
            and action in required
            and set(args) == required[action] | {"action"}
        )
        keys, _, route, _ = held
        async with self.lock:
            data = await self.load()
            k = scope(turn, held)
            apps = dict(data.get(k, {}))
            player = turn.house.hass.states.get(keys[0])
            require(
                player
                and player.state not in ("unknown", "unavailable")
                and not player.attributes.get("restored"),
                "unavailable",
            )
            source = player.attributes.get("source_list")
            require(
                isinstance(source, (list, tuple)) and 0 < len(source) <= 512,
                "catalog_unavailable",
            )
            if action == "list":
                result = {}
                for name in source:
                    if safe_label(name) and slot(name) in apps:
                        television.resolve_app(name, source)
                        result[name] = verify_level(apps[slot(name)], route)
                return dict(
                    status="ok",
                    levels=result,
                    default=route.movie,
                    maximum=route.ceiling,
                    unavailable=len(apps) - len(result),
                )
            name = args["app"]
            require(safe_label(name))
            installed = television.resolve_app(name, source)
            require(safe_label(installed) and slot(name) == slot(installed), "changed")
            item = slot(installed)
            if action == "status":
                return dict(
                    status="ok",
                    app=installed,
                    level=verify_level(apps.get(item, route.movie), route),
                    saved=item in apps,
                    default=route.movie,
                    maximum=route.ceiling,
                )
            if action == "forget":
                require(item in apps, "not_found")
                del apps[item]
                outcome = dict(forgotten=True, level=route.movie)
            else:
                require(item in apps or len(apps) < 64, "memory_full")
                apps[item] = verify_level(args["level"], route)
                outcome = dict(saved=True, level=apps[item])
            updated = {**data, k: apps}
            if not apps:
                updated.pop(k)
            validate(updated)
            try:
                await self.store.async_save(updated)
            except Exception as exc:
                self.entries = None
                raise Refusal("storage_unavailable") from exc
            self.entries = updated
            scope(turn, held)
            return dict(status="ok", app=installed, **outcome)


async def handle(turn, args):
    store = turn.house.movie_levels
    require(store is not None, "not_configured")
    held = viewing.resources(turn)
    with turn.house.reserve(held[0]):
        return await store.manage(turn, held, args)


async def target(turn, held, args):
    route = held[2]
    if "volume" in args:
        return verify_level(args["volume"], route)
    store = turn.house.movie_levels
    if store and args.get("app"):
        v = await store.read(turn, held, args["app"])
        if v is not None:
            return v
    return route.movie
