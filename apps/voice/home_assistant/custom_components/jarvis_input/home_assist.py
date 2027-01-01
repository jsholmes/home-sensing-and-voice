"""HA's Assist API. Never forward its general prompt, entity catalog or admin API."""

from __future__ import annotations

from .home_model import Refusal, clean, string

TIMERS = {
    "start": "HassStartTimer",
    "status": "HassTimerStatus",
    "cancel": "HassCancelTimer",
    "add": "HassIncreaseTimer",
    "subtract": "HassDecreaseTimer",
    "pause": "HassPauseTimer",
    "resume": "HassUnpauseTimer",
}


def timer_input(args):
    if args == {"action": "status", "scope": "rooms"}:
        return TIMERS["status"], {}
    if not isinstance(args, dict) or args.keys() - {"action", "name", "seconds"}:
        raise Refusal("invalid")
    action = args.get("action")
    if not isinstance(action, str) or action not in TIMERS:
        raise Refusal("invalid")
    slots = {}
    if "name" in args:
        if not string(args["name"]) or len(args["name"]) > 48:
            raise Refusal("invalid")
        slots["name"] = clean(args["name"])
    if action in {"start", "add", "subtract"}:
        seconds = args.get("seconds")
        if type(seconds) is not int or not 1 <= seconds <= 86400:
            raise Refusal("invalid_duration")
        for key, scale in (("hours", 3600), ("minutes", 60), ("seconds", 1)):
            value, seconds = divmod(seconds, scale)
            if value:
                slots[key] = value
    elif "seconds" in args:
        raise Refusal("invalid")
    return TIMERS[action], slots


def shopping_input(args):
    if not isinstance(args, dict) or args.keys() - {"action", "item"}:
        raise Refusal("invalid")
    action = args.get("action")
    if action == "list" and "item" not in args:
        return action, None
    if action not in ("add", "complete") or not string(args.get("item")):
        raise Refusal("invalid")
    return action, clean(args["item"], 96)


def room_label(hass, device):
    """Resolve a permitted timer's current device area. Never expose IDs."""
    from homeassistant.helpers import area_registry as ar, device_registry as dr

    if not isinstance(device, str) or not device:
        return None
    entry = dr.async_get(hass).async_get(device)
    if not entry or entry.disabled_by or not entry.area_id:
        return None
    area = ar.async_get(hass).async_get_area(entry.area_id)
    return clean(area.name, 48) if area else None


def timer_result(data, *, room_for=None):
    slots = getattr(getattr(data, "original", None), "speech_slots", None) or {}
    rows = slots.get("timers") if isinstance(slots, dict) else None
    if not isinstance(rows, list) or any(not isinstance(t, dict) for t in rows):
        return {"status": "unconfirmed"}
    timers = []
    active = unlocated = 0
    if room_for is not None:
        if any(
            type(t.get("is_active")) is not bool
            or type(t.get("total_seconds_left")) is not int
            for t in rows
        ):
            return {"status": "unconfirmed"}
        active = sum(t["is_active"] for t in rows)
        rows = sorted(rows, key=lambda t: (not t["is_active"], t["total_seconds_left"]))
    for timer in rows[:12]:
        left = timer.get("total_seconds_left")
        item = {"name": clean(timer.get("name"), 48)}
        if type(left) is int:
            item["seconds_left"] = max(0, left)
        if type(timer.get("is_active")) is bool:
            item["running"] = timer["is_active"]
        if room_for is not None:
            device = timer.get("device_id")
            room = room_for(device) if isinstance(device, str) and device else None
            if room and clean(room, 48) and clean(room, 48) != device:
                item["room"] = clean(room, 48)
            else:
                unlocated += 1
        timers.append(item)
    out = {"status": "ok", "timers": timers, "total": len(rows)}
    if room_for is not None:
        out.update(
            scope="visible_rooms",
            running=active,
            omitted=len(rows) - len(timers),
            unlocated=unlocated,
        )
    return out


class Assist:
    def __init__(self, hass, context, device_id):
        from homeassistant.helpers import llm

        self.hass = hass
        self.context = llm.LLMContext(
            platform="jarvis_input",
            context=context,
            language="en",
            assistant="conversation",
            device_id=device_id,
            agent_id="conversation.jarvis_realtime",
        )
        self.api = None

    async def get(self):
        from homeassistant.helpers import llm

        if self.api is None:
            self.api = await llm.async_get_api(
                self.hass, llm.LLM_API_ASSIST, self.context
            )
        return self.api

    def tool(self, key):
        if not self.api:
            return None
        return next(
            (
                tool
                for tool in self.api.tools
                if getattr(tool, "intent_type", None) == key or tool.name == key
            ),
            None,
        )

    async def invoke(self, key, slots):
        from homeassistant.helpers import llm

        tool = self.tool(key)
        if not tool:
            raise Refusal("not_configured")
        result = await self.api.async_call_tool(
            llm.ToolInput(tool_name=tool.name, tool_args=slots)
        )
        data = result.data
        if (
            result.error
            or not isinstance(data, dict)
            or data.get("error")
            or data.get("response_type") == "error"
            or (data.get("data") or {}).get("failed")
        ):
            raise Refusal("unconfirmed")
        return data

    def resolve(self, cmd):
        """Only use a service intent if its own resolver returns the exact pinned set."""
        from homeassistant.helpers import intent, llm

        if (
            not cmd.intent
            or not self.tool(cmd.intent)
            or any(not p.exposed for p in cmd.targets)
        ):
            return None
        handler = next(
            (i for i in intent.async_get(self.hass) if i.intent_type == cmd.intent),
            None,
        )
        if not isinstance(handler, intent.DynamicServiceIntentHandler):
            return None
        wanted = {p.eid for p in cmd.targets}
        locations = {p.attrs.get("location") for p in cmd.targets}
        area = next(iter(locations)) if len(locations) == 1 else None
        name = cmd.targets[0].friendly if len(wanted) == 1 else None
        if name == "all":
            return None
        if not name and not area:
            return None
        if handler.required_domains and cmd.domain not in handler.required_domains:
            return None
        constraints = intent.MatchTargetsConstraints(
            name=name or None,
            area_name=area or None,
            domains={cmd.domain},
            features=handler.required_features,
            states=handler.required_states,
            assistant=self.context.assistant,
        )
        match = intent.async_match_targets(
            self.hass,
            constraints,
            llm.async_get_match_preferences(self.hass, self.context),
        )
        if not match.is_match or {s.entity_id for s in match.states} != wanted:
            return None
        slots = dict(cmd.slots or {})
        if name:
            slots["name"] = name
        if area:
            slots["area"] = area
        if not handler.required_domains:
            slots["domain"] = [cmd.domain]
        # Validate with the actual handler. Pass raw values so percentages are converted once.
        handler.async_validate_slots({k: {"value": v} for k, v in slots.items()})
        return slots

    async def timer(self, args, check):
        key, slots = timer_input(args)
        await self.get()
        check()
        data = await self.invoke(key, slots)
        if args["action"] == "status":
            check()
            if args.get("scope") == "rooms":
                return timer_result(
                    data, room_for=lambda device: room_label(self.hass, device)
                )
            return timer_result(data)
        return {
            "status": "ok",
            "action": args["action"],
            **({"seconds": args["seconds"]} if "seconds" in args else {}),
        }

    async def shopping(self, args, points, check):
        action, item = shopping_input(args)
        lists = [p for p in points if p.kind == "shopping" and p.exposed]
        if len(lists) != 1:
            raise Refusal("not_configured")
        name = lists[0].friendly
        await self.get()
        check()
        if action == "list":
            data = await self.invoke(
                "todo__get_items", {"todo_list": name, "status": "needs_action"}
            )
            items = data.get("items")
            if not isinstance(items, list):
                raise Refusal("unavailable")
            return {
                "status": "ok",
                "total": len(items),
                "items": [clean(i.get("summary"), 96) for i in items[:40]],
            }
        key = "HassListAddItem" if action == "add" else "HassListCompleteItem"
        await self.invoke(key, {"name": name, "item": item})
        return {"status": "ok", "action": action, "item": item}
