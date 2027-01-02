"""Narrow device commands for selected catalog titles and the tvOS Search app."""

import asyncio
import re
import unicodedata

from .home_model import OFFLINE, Refusal, string

# Fixed destinations. Never accept a scheme, hostname, query, fragment or
# remote button supplied by a model, even over an authenticated channel.
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
SLUG = r"[A-Za-z0-9_-]{1,110}"
ROUTES = {
    "Netflix": ("https://www.netflix.com/", r"title/[0-9]{5,12}"),
    "Disney+": (
        "https://www.disneyplus.com/",
        rf"(?:browse/entity-{UUID}|(?:movies|series)/{SLUG}/[a-zA-Z0-9]{{8,20}})",
    ),
    "Hulu": ("https://www.hulu.com/", rf"(?:movie|series)/{SLUG}-{UUID}"),
    "HBO Max": ("https://play.hbomax.com/", rf"(?:movie|show)/{UUID}"),
    "Apple TV": (
        "https://tv.apple.com/",
        rf"us/(?:movie|show)/{SLUG}/umc\.cmc\.[a-z0-9]{{10,48}}",
    ),
    "Prime Video": ("https://www.amazon.com/", r"(?:gp/video/detail|dp)/[A-Z0-9]{10}"),
    "Paramount+": (
        "https://www.paramountplus.com/",
        rf"(?:movies/video/{SLUG}|shows/{SLUG})",
    ),
    "Peacock": (
        "https://www.peacocktv.com/",
        rf"(?:watch/asset/(?:movies|tv)/{SLUG}/{UUID}|stream-tv/{SLUG}|"
        rf"watch-online/tv/{SLUG}/[0-9]{{10,22}}(?:/seasons/[0-9]{{1,3}}/episodes/{SLUG}/{UUID})?)",
    ),
    "YouTube": ("youtube://", r"watch/[A-Za-z0-9_-]{11}"),
}
ALTERNATES = {
    "HBO Max": ("Max", "HBO"),
    "Prime Video": ("Amazon Prime Video",),
    "Apple TV": ("TV",),
}


def canonical(value):
    if not isinstance(value, str):
        return ""
    s = unicodedata.normalize("NFKC", value).casefold().replace("+", "plus")
    return "".join(c for c in s if c.isalnum())


def matches(app, name):
    return any(canonical(name) == canonical(a) for a in (app, *ALTERNATES.get(app, ())))


def installed(player, app):
    sources = player.attributes.get("source_list")
    if not isinstance(sources, (list, tuple)) or not sources:
        raise Refusal("catalog_unavailable")
    choices = [s for s in sources if string(s) and matches(app, s)]
    if len(choices) != 1:
        raise Refusal("ambiguous" if choices else "not_installed")
    return choices[0]


def destination(app, path):
    if (
        not string(app)
        or app not in ROUTES
        or not isinstance(path, str)
        or len(path) > 250
    ):
        raise Refusal("invalid")
    prefix, pattern = ROUTES[app]
    if not re.fullmatch(pattern, path):
        raise Refusal("unsupported_link")
    return prefix + path


def keyboard(hass, player_id):
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    player = registry.async_get(player_id)
    if not player or not player.device_id or not player.config_entry_id:
        raise Refusal("unavailable")
    sensors = [
        e.entity_id
        for e in er.async_entries_for_device(registry, player.device_id)
        if e.platform == "apple_tv"
        and e.entity_id.startswith("binary_sensor.")
        and e.config_entry_id == player.config_entry_id
        and not e.disabled_by
        and e.translation_key == "keyboard_focused"
    ]
    if len(sensors) != 1:
        raise Refusal("keyboard_unavailable")
    return player.config_entry_id, sensors[0]


async def send(house, check, context, domain, service, **data):
    if not house.hass.services.has_service(domain, service):
        raise Refusal("not_configured")
    check()
    house.verify()
    await house.hass.services.async_call(
        domain, service, data, blocking=True, context=context
    )


def fresh(state):
    return state and state.state not in OFFLINE and not state.attributes.get("restored")


async def search(house, player_id, query, context, check):
    if not string(query) or re.search(
        r"[@/\\{}<>]|https?:|\bwww\.|\b\d{7,}\b", query, re.IGNORECASE
    ):
        raise Refusal("invalid")
    hass = house.hass
    player = hass.states.get(player_id)
    source = installed(player, "Search")
    entry, sensor = keyboard(hass, player_id)
    if not hass.services.has_service("apple_tv", "set_keyboard_text"):
        raise Refusal("not_configured")
    focus = hass.states.get(sensor)
    if not fresh(focus) or focus.state != "off":
        raise Refusal("keyboard_busy")
    await send(
        house,
        check,
        context,
        "media_player",
        "select_source",
        entity_id=player_id,
        source=source,
    )
    for _ in range(25):
        await asyncio.sleep(0.1)
        player = hass.states.get(player_id)
        focus = hass.states.get(sensor)
        if (
            fresh(player)
            and player.attributes.get("app_name") == source
            and fresh(focus)
            and focus.state == "on"
            and keyboard(hass, player_id) == (entry, sensor)
        ):
            await send(
                house,
                check,
                context,
                "apple_tv",
                "set_keyboard_text",
                config_entry_id=entry,
                text=query,
            )
            return {"status": "search_sent"}
    return {"status": "focus_unconfirmed"}


TITLE_INTERVAL = 0.1
TITLE_CHECKS = 62


def exact(player, app, title, year, path=""):
    if not fresh(player):
        return False
    attrs = player.attributes
    if app == "Peacock" and "/episodes/" in path:
        episode = re.search(r"/seasons/([0-9]+)/episodes/[^/]+-episode-([0-9]+)/", path)
        return bool(
            episode
            and matches(app, attrs.get("app_name"))
            and canonical(attrs.get("media_series_title")) == canonical(title)
            and str(attrs.get("media_season")) == episode[1]
            and str(attrs.get("media_episode")) == episode[2]
        )
    if attrs.get("media_series_title"):
        return (
            matches(app, attrs.get("app_name"))
            and canonical(attrs["media_series_title"]) == canonical(title)
            and str(attrs.get("media_year", year)) == str(year)
        )
    return (
        matches(app, attrs.get("app_name"))
        and canonical(attrs.get("media_title")) == canonical(title)
        and str(attrs.get("media_year", year)) == str(year)
    )


async def launch(house, player_id, args, context, check, *, authorize_resume=None):
    app, path, title, year = (args[k] for k in ("app", "path", "title", "year"))
    if not string(title) or type(year) is not int or not 1880 <= year <= 2100:
        raise Refusal("invalid")
    uri = destination(app, path)
    hass = house.hass
    player = hass.states.get(player_id)
    installed(player, app)

    def playing():
        if hasattr(house, "movie_links"):
            from . import movie_handoff

            movie_handoff.remember(house, player_id, args)
        return {"status": "ok", "playing": True}

    if exact(player, app, title, year, path) and player.state == "playing":
        return {"status": "ok", "playing": True, "already": True}
    await send(
        house,
        check,
        context,
        "media_player",
        "play_media",
        entity_id=player_id,
        media_content_type="url",
        media_content_id=uri,
    )
    resumed = False
    saw_target = False
    original = player.attributes.get("app_name")
    # Fast players return on the first matching sample. Observe cold starts
    # without sending another link or selecting an onscreen button.
    for _ in range(TITLE_CHECKS):
        await asyncio.sleep(TITLE_INTERVAL)
        check()
        house.verify()
        current = hass.states.get(player_id)
        if not fresh(current):
            break
        foreground = current.attributes.get("app_name")
        if matches(app, foreground):
            saw_target = True
        elif saw_target or foreground and foreground != original:
            break
        if not exact(current, app, title, year, path):
            continue
        if current.state == "playing":
            return playing()
        # Do not send Select on a details, profile, rental or sign-in screen.
        # Resume only when we have a fresh matching paused media session.
        if (
            not resumed
            and current.state == "paused"
            and current is not player
            and not (player.state == "paused" and exact(player, app, title, year, path))
            and hass.services.has_service("media_player", "media_play")
        ):
            if authorize_resume is not None:
                await authorize_resume()
            if (
                hass.states.get(player_id) is not current
                or current.state != "paused"
                or not exact(current, app, title, year, path)
            ):
                break
            await send(
                house, check, context, "media_player", "media_play", entity_id=player_id
            )
            resumed = True
    return {
        "status": "sent",
        "app_active": bool(
            fresh(current) and matches(app, current.attributes.get("app_name"))
        ),
        "playing": None,
    }
