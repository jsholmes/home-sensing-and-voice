"""Supervision and bounded in-memory telemetry for the local camera bench."""

import asyncio
import ipaddress
import json
import math
import os
import re
import stat
import sys
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import VIEWS
from .worker import HEADER, MAX_JPEG

FRESH = 2.0
NETWORKS = tuple(
    map(
        ipaddress.IPv4Network,
        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"),
    )
)


def configuration(path: Path) -> dict[str, str]:
    """Read a private mapping. No discovery, DNS, arbitrary protocols or CLI URLs."""
    path = path.resolve()
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_mode & 0o077
        or info.st_uid != os.getuid()
        or info.st_size > 16384
        or any((parent / ".git").exists() for parent in path.parents)
    ):
        raise ValueError("unsafe file")

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate view")
        return obj

    data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    if not isinstance(data, dict) or not data or not data.keys() <= VIEWS.keys():
        raise ValueError("invalid views")
    paths = {
        "e331": {"/Preview_01_main", "/Preview_01_sub"},
        "c120": {"/stream1", "/stream2"},
        "wide": {"/stream1", "/stream2"},
        "tele": {"/stream6", "/stream7"},
    }
    devices: dict[str, tuple[str, int]] = {}
    for key, url in data.items():
        if (
            not isinstance(url, str)
            or not re.fullmatch(r"rtsp://[!-~]+", url)
            or any(c in url for c in "#\\")
        ):
            raise ValueError("invalid URL")
        parts = urlsplit(url)
        address = ipaddress.IPv4Address(parts.hostname or "")
        if (
            not any(address in network for network in NETWORKS)
            or parts.netloc.count("@") > 1
            or parts.port == 0
            or "?" in url
            or parts.path not in paths[key]
        ):
            raise ValueError("invalid endpoint")
        endpoint = (str(address), parts.port or 554)
        device = VIEWS[key][0]
        if devices.setdefault(device, endpoint) != endpoint:
            raise ValueError("mismatched lens hosts")
    if len(set(devices.values())) != len(devices):
        raise ValueError("duplicate device")
    return data


class View:
    def __init__(self, key: str, now: float):
        self.key = key
        self.since = now
        self.started = now
        self.state = "connecting"
        self.image = b""
        self.last: float | None = None
        self.preview_ms: float | None = None
        self.image_at: float | None = None
        self.reason: str | None = None
        self.gap: float | None = None
        self.reconnects = 0
        self.pts: float | None = None
        self.pts_status = "unknown"
        self.pts_origin: float | None = None
        self.transitions = 0
        self.frames = 0
        self.size = (0, 0)
        self.retries = 0
        self.outages = 0
        self.downtime = 0.0
        self.recovery: float | None = None
        self.first: float | None = None
        self.samples: deque[tuple[float, float, int, int]] = deque(maxlen=600)
        self.history: deque[tuple[float, str]] = deque([(now, self.state)], maxlen=256)

    def switch(self, state: str, now: float) -> bool:
        if self.state == state:
            return False
        if self.gap is not None:
            self.downtime += now - self.gap
            if state == "online":
                self.recovery = now - self.gap
                self.reconnects += 1
            self.gap = None
        if state == "offline" and self.state == "online":
            self.outages += 1
            self.gap = self.last
        if state != "online":
            self.image = b""
            self.image_at = None
            self.samples.clear()
            self.preview_ms = self.pts = self.pts_origin = None
            self.pts_status = "unknown"
            self.size = (0, 0)
        self.transitions += 1
        self.state = state
        self.since = now
        self.history.append((now, state))
        return True

    def accept(
        self,
        now: float,
        width: int,
        height: int,
        decode: float,
        data: bytes,
        count: int = 1,
        packet_bytes: int = 0,
        pts: float | None = None,
    ) -> None:
        self.samples.append((now, decode, count, packet_bytes))
        if not count:
            return
        self.frames += count
        self.last = now
        if self.first is None:
            self.first = now - self.started
        self.size = (width, height)
        if data:
            self.image = data
            self.image_at = now
        # A relative presentation clock cannot establish capture time. Flag
        # discontinuities until reconnect, including a growing playback lag.
        if pts is None or not math.isfinite(pts):
            self.pts_status = "unknown"
            self.pts = self.pts_origin = None
        elif self.pts_status != "discontinuity":
            if self.pts_origin is None:
                self.pts_origin = now - pts
            elif (
                self.pts is None
                or pts <= self.pts
                or now - pts - self.pts_origin >= FRESH
            ):
                self.pts_status = "discontinuity"
            else:
                self.pts_status = "advancing"
            self.pts = pts

    def snapshot(self, now: float) -> dict[str, object]:
        samples = [s for s in self.samples if now - s[0] <= 5]
        fps = decode = bitrate = None
        if samples and self.state == "online":
            costs = sorted(s[1] for s in samples)
            decode = round(costs[math.ceil(len(costs) * 0.95) - 1], 2)
            span = samples[-1][0] - samples[0][0]
            if span >= 0.5:
                fps = round(sum(s[2] for s in samples[1:]) / span, 1)
                bitrate = round(sum(s[3] for s in samples[1:]) * 8 / span / 1000, 1)
        name, role = VIEWS[self.key]
        return {
            "id": self.key,
            "device": name,
            "reason": self.reason,
            "reconnects": self.reconnects,
            "pts_status": self.pts_status,
            "video_kbps": bitrate,
            "decode_calls": len(samples),
            "history_truncated": self.transitions + 1 > len(self.history),
            "name": name,
            "role": role,
            "state": self.state,
            "width": self.size[0],
            "height": self.size[1],
            "frames": self.frames,
            "fps": fps,
            "decode_p95_ms": decode,
            "preview_ms": self.preview_ms,
            "age_ms": None if self.last is None else round((now - self.last) * 1000),
            "startup_ms": None if self.first is None else round(self.first * 1000),
            "outages": self.outages,
            "retries": self.retries,
            "outage_s": round(
                self.downtime + (now - self.gap if self.gap is not None else 0), 2
            ),
            "recovery_ms": None
            if self.recovery is None
            else round(self.recovery * 1000),
            "history": [[round(t - self.started, 3), s] for t, s in self.history],
        }


class Bench:
    def __init__(self, urls: dict[str, str] | None = None):
        self.urls = urls
        self.started = time.monotonic()
        self.utc = datetime.now(UTC).isoformat()
        self.views = {
            k: View(k, self.started) for k in VIEWS if urls is None or k in urls
        }
        self.processes: dict[str, asyncio.subprocess.Process] = {}
        self.blocked_until: dict[str, float] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.events: deque[dict[str, object]] = deque(maxlen=100)
        self.test: dict[str, object] = {"status": "idle"}
        self.exercise: asyncio.Task[None] | None = None
        self.paused = False
        self.busy = False

    def switch(self, v: View, state: str) -> None:
        now = time.monotonic()
        if v.switch(state, now):
            self.events.appendleft(
                {"at": round(now - self.started, 2), "id": v.key, "state": state}
            )

    def start(self) -> None:
        self.paused = False
        for v in self.views.values():
            self.switch(v, "connecting")
            self.tasks[v.key] = asyncio.create_task(self.supervise(v))

    async def stop(self) -> None:
        self.paused = True
        if self.exercise and not self.exercise.done():
            self.exercise.cancel()
            await asyncio.gather(self.exercise, return_exceptions=True)
            self.test = {"status": "cancelled"}
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        self.tasks.clear()
        self.blocked_until.clear()
        for v in self.views.values():
            self.switch(v, "paused")

    async def read_worker(self, v: View) -> None:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "apps.sensing.cameras.worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={
                k: os.environ[k]
                for k in ("PATH", "LANG", "SYSTEMROOT")
                if k in os.environ
            },
        )
        self.processes[v.key] = process
        try:
            assert process.stdin and process.stdout
            url = self.urls[v.key] if self.urls is not None else None
            process.stdin.write(json.dumps([v.key, url]).encode() + b"\n")
            await process.stdin.drain()
            process.stdin.close()
            timeout = 8.0
            while True:
                async with asyncio.timeout(timeout):
                    raw = await process.stdout.readexactly(HEADER.size)
                    n, w, h, count, packet_bytes, ms, ready, pts = HEADER.unpack(raw)
                    if (
                        n > MAX_JPEG
                        or (count and (not w or not h))
                        or (not count and n)
                        or not math.isfinite(ms)
                        or not math.isfinite(ready)
                    ):
                        raise ValueError
                    data = await process.stdout.readexactly(n)
                now = time.monotonic()
                if now - ready >= FRESH or (v.state != "online" and count and not data):
                    raise ValueError
                if v.last is not None and v.state == "online" and now - v.last >= FRESH:
                    raise TimeoutError
                if data:
                    v.preview_ms = round((now - ready) * 1000, 2)
                v.accept(now, w, h, ms, data, count, packet_bytes, pts)
                if not count:
                    continue
                self.switch(v, "online")
                timeout = FRESH
        finally:
            self.processes.pop(v.key, None)
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.communicate()

    async def supervise(self, v: View) -> None:
        backoff = 0.5
        while True:
            try:
                if time.monotonic() < self.blocked_until.get(v.key, 0):
                    raise OSError
                await self.read_worker(v)
            except (OSError, ValueError, EOFError):
                if v.state == "online":
                    backoff = 0.5
                self.switch(v, "offline")
                await asyncio.sleep(backoff)
                v.retries += 1
                backoff = min(backoff * 2, 8)

    async def recover(self, keys: list[str]) -> None:
        # Stop the synthetic sources, then require newly decoded frames.
        before = {k: self.views[k].outages for k in keys}
        for k in keys:
            self.blocked_until[k] = time.monotonic() + 2.5
            worker = self.processes.get(k)
            if worker and worker.returncode is None:
                try:
                    worker.kill()
                except ProcessLookupError:
                    pass
        try:
            async with asyncio.timeout(10):
                while not all(
                    self.views[k].state == "online"
                    and self.views[k].outages > before[k]
                    for k in keys
                ):
                    await asyncio.sleep(0.05)
            self.test["status"] = "passed"
        except TimeoutError:
            self.test["status"] = "failed"

    async def control(self, action: str) -> bool:
        if self.busy:
            return False
        self.busy = True
        try:
            if action == "pause" and not self.paused:
                await self.stop()
            elif action == "resume" and self.paused:
                self.start()
            elif (
                self.urls is None
                and self.test["status"] != "running"
                and not self.paused
                and action in {"all", "e331", "c120", "c246d"}
            ):
                keys = {"all": list(VIEWS), "c246d": ["wide", "tele"]}.get(
                    action, [action]
                )
                if any(self.views[k].state != "online" for k in keys):
                    return False
                self.test = {
                    "status": "running",
                    "views": keys,
                    "at": round(time.monotonic() - self.started, 2),
                }
                self.exercise = asyncio.create_task(self.recover(keys))
            else:
                return False
            return True
        finally:
            self.busy = False

    def snapshot(self) -> dict[str, object]:
        now = time.monotonic()
        for v in self.views.values():
            if v.state == "online" and v.last is not None and now - v.last >= FRESH:
                self.switch(v, "offline")
        views = [v.snapshot(now) for v in self.views.values()]
        for view in views:
            if self.urls is None:
                view["pts_status"] = "synthetic"
            view["codec"] = (
                ("mjpeg" if self.urls is None else "h264") if view["frames"] else None
            )
        return {
            "schema": 1,
            "device_count": len({v["device"] for v in views}),
            "camera_latency_ms": None,
            "lens_skew_ms": None,
            "source_drops": None,
            "camera_verified": False,
            "events_truncated": sum(v.transitions for v in self.views.values())
            > len(self.events),
            "timing": {
                "window_s": 5,
                "stale_after_s": FRESH,
                "age_ms": "since local frame receipt",
                "decode_p95_ms": "local decode call p95",
                "preview_ms": "local packet ready to preview received by supervisor",
            },
            "mode": "synthetic" if self.urls is None else "live",
            "started_utc": self.utc,
            "elapsed_s": round(now - self.started, 3),
            "paused": self.paused,
            "recording": False,
            "views": views,
            "events": list(self.events),
            "recovery_test": self.test.copy(),
        }
