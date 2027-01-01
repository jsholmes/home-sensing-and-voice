"""Private, opt-in local controller. Only fixed verbs, no model-provided remote names."""

import asyncio
import json
import re
from pathlib import Path

from .home_model import Point, Refusal, normalize, plan

PLATFORM = "paired_savant"


async def exchange(house, command, check):
    import asyncssh

    cfg = house.policy["savant"]
    folder = Path(house.hass.config.path(".jarvis_paired")) / "savant"

    def credentials():
        key = folder / "operator"
        if key.is_symlink() or key.stat().st_mode & 0o077:
            raise Refusal("unavailable")
        return asyncssh.read_private_key(key), asyncssh.read_known_hosts(
            str(folder / "known_hosts")
        )

    private, known = await house.hass.async_add_executor_job(credentials)
    async with asyncio.timeout(4):
        async with asyncssh.connect(
            cfg["host"],
            username=cfg["username"],
            known_hosts=known,
            config=None,
            client_keys=[private],
            agent_path=None,
            preferred_auth="publickey",
            connect_timeout=2,
        ) as conn:
            check()
            house.verify()
            result = await conn.run(
                "jarvis-v1 " + command, check=False, request_pty=False
            )
            if result.exit_status != 0 or len(result.stdout) > 24576:
                raise Refusal("unconfirmed" if " " in command else "unavailable")
            return json.loads(result.stdout)


async def extra(house, topic, check):
    if not house.policy.get("savant") or topic not in ("climate", "scene"):
        return []
    data = await exchange(house, "climate" if topic == "climate" else "scenes", check)
    if topic == "scene":
        return [
            Point(
                "scene.savant_" + pin,
                "scene",
                "Savant",
                name,
                "unknown",
                {},
                PLATFORM,
                False,
                identity=pin,
            )
            for pin, name in data["scenes"].items()
            if re.fullmatch("[0-9a-f]{64}", pin)
        ]
    points = []
    for row in data["zones"]:
        zone, room, mode = row["id"], row["room"], row["mode"]
        if not re.fullmatch(r"[0-9]{3}", zone):
            raise Refusal("unavailable")
        attrs = dict(
            unit="°F",
            min_temp=55,
            max_temp=82,
            modes=row["modes"],
            current_temperature=row.get("temp"),
            heat=row.get("heat"),
            cool=row.get("cool"),
            target=row.get(mode) if mode in ("heat", "cool") else None,
            programs=[
                {k: v for k, v in p.items() if k != "zones"}
                for p in data["schedules"]
                if zone in p["zones"] and p["enabled"]
            ],
        )
        points.append(
            Point(
                "climate.savant_" + zone,
                "climate",
                room,
                "Thermostat",
                mode,
                attrs,
                PLATFORM,
                False,
                identity=zone,
            )
        )
    return points


async def prepare(house, requests, check):
    kinds = (
        {
            s["kind"]
            for s in requests
            if isinstance(s, dict) and s.get("kind") in ("scene", "climate")
        }
        if isinstance(requests, list)
        else set()
    )
    if not kinds or not house.policy.get("savant"):
        return house.prepare(requests)
    items = list(house.points())
    for topic in sorted(kinds):
        items.extend(await extra(house, topic, check))
    steps = plan(items, requests, house.here, house.aliases)
    if uses(steps):
        if len(steps) != 1 or len(steps[0].targets) != 1:
            raise Refusal("split_request")
        step, p = steps[0], steps[0].targets[0]
        if step.kind == "scene" and normalize(requests[0].get("name")) != normalize(
            p.name
        ):
            raise Refusal("need_name")
        if step.kind == "climate" and step.action == "set":
            if p.state not in ("heat", "cool"):
                raise Refusal("select_mode_first")
            if int(step.value) != step.value:
                raise Refusal("whole_degrees_only")
    return steps


def uses(steps):
    return any(p.platform == PLATFORM for s in steps for p in s.targets)


async def send(house, step, check):
    (p,) = step.targets
    if p.kind == "scene" and step.action == "activate":
        if not re.fullmatch("[0-9a-f]{64}", p.identity):
            raise Refusal("invalid")
        cmd = "scene " + p.identity
    elif p.kind == "climate" and step.action in ("heat", "cool", "auto", "off", "set"):
        if not re.fullmatch("[0-9]{3}", p.identity):
            raise Refusal("invalid")
        change = (
            f"{p.state} {int(step.value)}"
            if step.action == "set"
            else "mode " + step.action
        )
        cmd = f"change {p.identity} {change} {p.state} {p.attrs['heat']} {p.attrs.get('cool') or 0}"
    else:
        raise Refusal("unsupported")
    reply = await exchange(house, cmd, check)
    status = reply.get("status")
    receipt = {}
    if p.kind == "climate" and step.action == "set" and status == "ok":
        receipt = dict(
            mode=p.state,
            previous_target=p.attrs["target"],
            target=step.value,
            unit="°F",
        )
    return {
        **receipt,
        "status": status if status in ("ok", "sent") else "unconfirmed",
        "targets": 1,
        "confirmed": int(status == "ok"),
    }
