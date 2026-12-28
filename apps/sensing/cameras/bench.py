"""Supervision and bounded in-memory telemetry for the local camera bench."""

import asyncio
import ipaddress
import json
import math
import os
import re
import signal
import stat
import sys
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

from . import VIEWS
from .transport import AUTH_FAILED, REDIRECT_BLOCKED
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
    STARTUP = 8.0  # one deadline from launch through the first preview
    STABLE = 5.0  # online time that earns a fresh retry backoff
    BLOCK = 2.5
    RECOVERY = 10.0
    HALT: ClassVar[dict[int, str]] = {
        AUTH_FAILED: "auth_failed",
        REDIRECT_BLOCKED: "redirect_blocked",
    }

    def __init__(self, urls: dict[str, str] | None = None):
        self.urls = urls
        self.started = time.monotonic()
        self.utc = datetime.now(UTC).isoformat()
        self.views = {
            k: View(k, self.started) for k in VIEWS if urls is None or k in urls
        }
        self.processes: dict[str, asyncio.subprocess.Process] = {}
        self.killed: set[asyncio.subprocess.Process] = set()
        self.sessions = dict.fromkeys(self.views, 0)
        self.blocked_until: dict[str, float] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.stopping: asyncio.Task[None] | None = None
        self.events: deque[dict[str, object]] = deque(maxlen=100)
        self.test: dict[str, object] = {"status": "idle"}
        self.exercise: asyncio.Task[None] | None = None
        self.paused = False

    def switch(self, v: View, state: str) -> None:
        now = time.monotonic()
        if v.switch(state, now):
            self.events.appendleft(
                {"at": round(now - self.started, 2), "id": v.key, "state": state}
            )

    def fail(self, v: View, error: Exception) -> None:
        """Clear the preview and keep a fixed reason. Never expose error text."""
        if self.paused:
            return
        v.reason = (
            "timeout"
            if isinstance(error, TimeoutError)
            else "worker_exit"
            if isinstance(error, EOFError)
            else "invalid_frame"
            if isinstance(error, ValueError)
            else "worker_error"
        )
        self.switch(v, "offline")

    def start(self) -> None:
        if self.tasks:  # already running, or still stopping
            return
        self.paused = False
        for v in self.views.values():
            v.reason = None
            self.switch(v, "connecting")
            self.tasks[v.key] = asyncio.create_task(self.supervise(v))

    async def stop(self) -> None:
        """Hide every preview before the first await, then finish despite cancellation."""
        if self.stopping is None or self.stopping.done():
            self.paused = True
            pending = list(self.tasks.values())
            if self.exercise and not self.exercise.done():
                self.test = {"status": "cancelled"}
                pending.append(self.exercise)
            for v in self.views.values():
                v.reason = None
                self.switch(v, "paused")
            for process in self.processes.values():
                self.kill(process)
            for task in pending:
                task.cancel()
            self.stopping = asyncio.create_task(self.drain(pending))
        await self.settle(self.stopping)

    async def drain(self, pending: list[asyncio.Task[None]]) -> None:
        await asyncio.gather(*pending, return_exceptions=True)
        self.tasks.clear()
        self.blocked_until.clear()

    @staticmethod
    async def settle[T](task: asyncio.Task[T]) -> T:
        """Wait for owned cleanup to end, then deliver any cancellation."""
        cancelled = False
        while not task.done():
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
        return task.result()

    def kill(self, process: asyncio.subprocess.Process) -> None:
        # Process.kill() polls waitpid and can steal the status from asyncio's
        # child watcher, which loses the exit code. Signal at most once instead.
        if process.returncode is None and process not in self.killed:
            self.killed.add(process)
            try:
                os.kill(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    async def reap(
        self, key: str, process: asyncio.subprocess.Process, grace: float = 0
    ) -> int | None:
        """Collect a worker. A grace period lets one that is exiting report why."""

        async def finish() -> None:
            output = asyncio.create_task(process.communicate())
            if grace:
                await asyncio.wait({output}, timeout=grace)
            if not output.done():
                self.kill(process)
            await output

        try:
            await self.settle(asyncio.create_task(finish()))
        finally:
            self.processes.pop(key, None)
            self.killed.discard(process)
        return process.returncode

    async def spawn(self, key: str) -> asyncio.subprocess.Process:
        # Cancelling asyncio's own launch would orphan or double-reap the child.
        launch = asyncio.create_task(
            asyncio.create_subprocess_exec(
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
        )
        try:
            process = await self.settle(launch)
        except asyncio.CancelledError:
            if not launch.cancelled() and launch.exception() is None:
                await self.reap(key, launch.result())
            raise
        self.processes[key] = process
        return process

    async def read_worker(self, v: View) -> bool:
        """Run one worker until it fails. Return whether it had been stable."""
        process = await self.spawn(v.key)
        online: float | None = None
        last: float | None = None
        try:
            assert process.stdin and process.stdout
            async with asyncio.timeout(self.STARTUP) as deadline:
                url = self.urls[v.key] if self.urls is not None else None
                process.stdin.write(json.dumps([v.key, url]).encode() + b"\n")
                await process.stdin.drain()
                process.stdin.close()
                while True:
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
                    if not 0 <= now - ready < FRESH or (
                        v.state != "online" and count and not data
                    ):
                        raise ValueError
                    if last is not None and now - last >= FRESH:
                        raise TimeoutError
                    if data:
                        v.preview_ms = round((now - ready) * 1000, 2)
                    v.accept(now, w, h, ms, data, count, packet_bytes, pts)
                    if not count:
                        continue
                    v.reason = None
                    self.switch(v, "online")
                    if online is None:
                        online = now
                        self.sessions[v.key] += 1
                    last = now
                    deadline.reschedule(asyncio.get_running_loop().time() + FRESH)
        except Exception as error:  # noqa: BLE001 - always reap and redact worker errors
            self.fail(v, error)
            grace = 1.0 if isinstance(error, EOFError) else 0
            code = await self.reap(v.key, process, grace)
            if code in self.HALT:
                v.reason = self.HALT[code]
        except asyncio.CancelledError:
            await self.reap(v.key, process)
            raise
        return online is not None and time.monotonic() - online >= self.STABLE

    async def supervise(self, v: View) -> None:
        backoff = 0.5
        while True:
            stable = False
            try:
                stable = await self.read_worker(v)
            except Exception as error:  # noqa: BLE001 - keep supervising after failed launches
                self.fail(v, error)
            if v.reason in self.HALT.values():
                return  # retrying cannot help until someone pauses and resumes
            if stable:
                backoff = 0.5
            if self.blocked_until.get(v.key, 0) > time.monotonic():
                backoff = 0.5
                while (wait := self.blocked_until.get(v.key, 0) - time.monotonic()) > 0:
                    await asyncio.sleep(wait)
            else:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 8)
            v.retries += 1

    async def recover(self, keys: list[str]) -> None:
        # Stop the synthetic sources, then require previews from new workers.
        test = self.test
        before = {k: self.sessions[k] for k in keys}
        for k in keys:
            self.blocked_until[k] = time.monotonic() + self.BLOCK
            if worker := self.processes.get(k):
                self.kill(worker)
        passed = False
        try:
            async with asyncio.timeout(self.RECOVERY):
                while not all(
                    self.sessions[k] > before[k]
                    and self.views[k].state == "online"
                    and self.views[k].image
                    for k in keys
                ):
                    await asyncio.sleep(0.05)
            passed = True
        except TimeoutError:
            pass
        finally:
            test["status"] = "passed" if passed else "failed"

    async def control(self, action: str) -> bool:
        if action == "pause":
            await self.stop()
            return True
        if action == "resume":
            if not self.paused or self.tasks:
                return False
            self.start()
            return True
        keys = {"all": list(self.views), "c246d": ["wide", "tele"]}.get(
            action, [action]
        )
        if (
            self.urls is not None
            or self.paused
            or self.test["status"] == "running"
            or any(k not in self.views or self.views[k].state != "online" for k in keys)
        ):
            return False
        self.test = {
            "status": "running",
            "views": keys,
            "at": round(time.monotonic() - self.started, 2),
        }
        self.exercise = asyncio.create_task(self.recover(keys))
        return True

    def snapshot(self) -> dict[str, object]:
        now = time.monotonic()
        for v in self.views.values():
            if v.state == "online" and v.last is not None and now - v.last >= FRESH:
                v.reason = "timeout"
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
