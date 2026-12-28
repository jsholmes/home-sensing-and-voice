"""Decoder supervision against tiny synthetic workers. No media, network or devices."""

import asyncio
import gc
import os
import sys
import unittest
import warnings
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

from apps.sensing.cameras.bench import Bench, View

PRELUDE = """
import json, struct, sys, time
key, url = json.loads(sys.stdin.buffer.readline())
def send(data=b"jpeg", age=0.0):
    sys.stdout.buffer.write(
        struct.pack("!IIIIIddd", len(data), 320, 240, 1, 50, 1.0, time.monotonic() - age, float("nan")) + data)
    sys.stdout.buffer.flush()
"""
STREAM = "while True:\n    send(); time.sleep(0.02)\n"
HANG = "time.sleep(60)\n"
spawn = asyncio.create_subprocess_exec


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def until(check: Callable[[], bool], limit: float = 6) -> None:
    async with asyncio.timeout(limit):
        while not check():
            await asyncio.sleep(0.005)


class SupervisionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.script: Callable[[int], str] = lambda launch: STREAM
        self.pids: list[int] = []
        self.launches = 0
        self.refuse = 0

        async def launch(*args: Any, **options: Any) -> asyncio.subprocess.Process:
            self.launches += 1
            if self.launches <= self.refuse:
                raise RuntimeError("synthetic spawn failure")
            code = PRELUDE + self.script(self.launches)
            process = await spawn(sys.executable, "-S", "-c", code, **options)
            self.pids.append(process.pid)
            return process

        for patcher in (
            patch("asyncio.create_subprocess_exec", launch),
            patch.object(Bench, "BLOCK", 0.3, create=True),
            patch.object(Bench, "RECOVERY", 3.0, create=True),
            patch.object(Bench, "STARTUP", 1.0, create=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncSetUp(self) -> None:
        # The child watcher logs when something else has already collected a child.
        # Debug mode also warns about slow callbacks, which says nothing about reaping.
        asyncio.get_running_loop().slow_callback_duration = 60
        self.enterContext(self.assertNoLogs("asyncio", "WARNING"))
        self.caught = self.enterContext(warnings.catch_warnings(record=True))
        warnings.simplefilter("always")

    async def finish(self, b: Bench) -> None:
        async with asyncio.timeout(5):
            await b.stop()
        self.assertFalse(b.processes)
        self.assertFalse(b.tasks)
        self.assertFalse([p for p in self.pids if alive(p)])
        await asyncio.sleep(0.02)
        gc.collect()
        self.assertEqual([str(w.message) for w in self.caught], [])

    def one(self) -> tuple[Bench, View]:
        b = Bench({"wide": "rtsp://127.0.0.1/synthetic"})
        return b, b.views["wide"]

    async def test_pause_is_immediate_shielded_and_idempotent(self) -> None:
        b = Bench()
        b.start()
        await until(lambda: all(v.image for v in b.views.values()))
        first = asyncio.create_task(b.control("pause"))
        second = asyncio.create_task(b.control("pause"))
        await asyncio.sleep(0)
        self.assertEqual({v.state for v in b.views.values()}, {"paused"})
        self.assertFalse(any(v.image for v in b.views.values()))
        self.assertFalse(await b.control("resume"))
        first.cancel()
        self.assertTrue(await second)
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertFalse(b.processes)
        self.assertFalse([p for p in self.pids if alive(p)])
        self.assertTrue(await b.control("pause"))
        self.assertTrue(await b.control("resume"))
        await until(lambda: all(v.image for v in b.views.values()))
        await self.finish(b)

    async def test_start_twice_keeps_one_worker(self) -> None:
        b, v = self.one()
        b.start()
        b.start()
        await until(lambda: bool(v.image))
        await asyncio.sleep(0.1)
        self.assertEqual(self.launches, 1)
        await self.finish(b)

    async def test_churn(self) -> None:
        b = Bench()
        for i in range(24):
            b.start()
            await asyncio.sleep(i % 8 * 0.008)
            task = asyncio.create_task(b.stop())
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.assertFalse(b.processes)
        await self.finish(b)

    async def test_exit_codes_halt_until_resume(self) -> None:
        for code, reason in ((41, "auth_failed"), (42, "redirect_blocked")):
            with self.subTest(reason):
                self.launches = 0
                self.script = lambda n, code=code: f"sys.exit({code})\n"  # type: ignore[misc]
                b, v = self.one()
                b.start()
                await until(lambda: v.reason == reason)  # noqa: B023 - awaited before next iteration
                await asyncio.sleep(0.8)
                self.assertEqual((v.state, v.retries, self.launches), ("offline", 0, 1))
                self.script = lambda n: STREAM
                self.assertTrue(await b.control("pause"))
                self.assertTrue(await b.control("resume"))
                await until(lambda: v.state == "online")  # noqa: B023
                self.assertIsNone(v.reason)
                await self.finish(b)

    async def test_ordinary_exit_and_unexpected_error_retry(self) -> None:
        self.refuse = 1
        self.script = lambda n: "sys.exit(1)\n" if n == 2 else STREAM
        b, v = self.one()
        b.start()
        await until(lambda: v.state == "online")
        self.assertEqual((v.retries, self.launches), (2, 3))
        await self.finish(b)

    async def test_startup_deadline_and_freshness(self) -> None:
        for script in (HANG, "send()\n" + HANG, "send(age=5)\n" + HANG):
            with self.subTest(script), patch("apps.sensing.cameras.bench.FRESH", 0.3):
                self.launches = 0
                self.script = lambda n, script=script: script  # type: ignore[misc]
                b, v = self.one()
                b.start()
                await until(lambda: v.state == "offline", 3)  # noqa: B023
                self.assertEqual(v.image, b"")
                self.assertIn(v.reason, {"timeout", "invalid_frame"})
                await self.finish(b)

    async def test_eof_while_worker_survives(self) -> None:
        self.script = lambda n: "import os; send(); os.close(1)\n" + HANG
        b, v = self.one()
        b.start()
        await until(lambda: v.state == "offline")
        await until(lambda: self.launches == 2)
        self.assertFalse(alive(self.pids[0]))
        await self.finish(b)

    async def test_drills_target_lenses_and_count_real_retries(self) -> None:
        b = Bench()
        b.start()

        def online() -> bool:
            return all(v.state == "online" for v in b.views.values())

        await until(online)
        self.assertFalse(await b.control("unknown"))
        expected = dict.fromkeys(b.views, 0)
        for action, keys in (
            ("wide", ["wide"]),
            ("tele", ["tele"]),
            ("c246d", ["wide", "tele"]),
            ("all", list(b.views)),
            ("wide", ["wide"]),
            ("wide", ["wide"]),
        ):
            self.assertTrue(await b.control(action), action)
            self.assertFalse(await b.control(action))
            assert b.exercise
            await b.exercise
            self.assertEqual(b.test["status"], "passed", action)
            for key in keys:
                expected[key] += 1
            self.assertEqual({k: v.retries for k, v in b.views.items()}, expected)
            self.assertTrue(online())
        self.assertEqual(self.launches, 4 + sum(expected.values()))
        await self.finish(b)

    async def test_recovery_needs_a_new_preview(self) -> None:
        self.script = lambda n: STREAM if n <= 4 else STREAM.replace("()", "(b'')", 1)
        b = Bench()
        b.start()
        await until(lambda: all(v.image for v in b.views.values()))
        self.assertTrue(await b.control("wide"))
        assert b.exercise
        await b.exercise
        self.assertEqual(b.test["status"], "failed")
        self.assertEqual(b.views["wide"].image, b"")
        await self.finish(b)

    async def test_pause_cancels_drill(self) -> None:
        b = Bench()
        b.start()
        await until(lambda: all(v.image for v in b.views.values()))
        self.assertTrue(await b.control("all"))
        await asyncio.sleep(0.05)
        self.assertTrue(await b.control("pause"))
        self.assertEqual(b.test["status"], "cancelled")
        await self.finish(b)


if __name__ == "__main__":
    unittest.main()
