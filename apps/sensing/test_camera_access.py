"""Only generated data and IPv4 loopback peers. Never use a configured camera."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from apps.sensing.cameras.bench import Bench, configuration


class MappingTest(unittest.TestCase):
    def test_paths_and_devices(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "example.json"
            host = "rtsp://127.0.0.1"
            good = {
                "e331": "rtsp://127.0.0.2/Preview_01_main",
                "c120": "rtsp://127.0.0.3/stream2",
                "wide": host + ":554/stream1",
                "tele": host + "/stream6",
            }
            source.write_text(json.dumps(good))
            source.chmod(0o600)
            self.assertEqual(configuration(source), good)
            for changes in (
                {"wide": host + "/stream6"},
                {"tele": host + "/stream1"},
                {"tele": host + "/stream2"},
                {"tele": "rtsp://127.0.0.2/stream7"},
                {"tele": host + ":555/stream7"},
                {"c120": host + "/stream2"},
                {"c120": host + "/stream1?x=1"},
                {"wide": "rtsp://user@a@127.0.0.1/stream1"},
            ):
                source.write_text(json.dumps(good | changes))
                with self.assertRaises(ValueError):
                    configuration(source)


class RejectedPeerTest(unittest.IsolatedAsyncioTestCase):
    async def test_redirect_and_auth_stop(self) -> None:
        redirected = 0

        async def unexpected(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            nonlocal redirected
            redirected += 1
            writer.close()

        async with await asyncio.start_server(unexpected, "127.0.0.1", 0) as sink:
            port = sink.sockets[0].getsockname()[1]
            for code, reason in [(302, "redirect_blocked"), (401, "auth_failed")]:
                attempts = 0

                async def refusal(
                    reader: asyncio.StreamReader,
                    writer: asyncio.StreamWriter,
                    code: int = code,
                ) -> None:
                    nonlocal attempts
                    attempts += 1
                    try:
                        await reader.readuntil(b"\r\n\r\n")
                        writer.write(f"RTSP/1.0 {code} Refused\r\nCSeq: 1\r\n".encode())
                        if code == 302:
                            writer.write(b"Loca")
                            await writer.drain()
                            await asyncio.sleep(0.02)
                            writer.write(
                                f"tion: rtsp://127.0.0.1:{port}/stream1\r\n".encode()
                            )
                        writer.write(b"\r\n")
                        await writer.drain()
                    finally:
                        writer.close()

                async with await asyncio.start_server(refusal, "127.0.0.1", 0) as peer:
                    address = peer.sockets[0].getsockname()[1]
                    bench = Bench({"c120": f"rtsp://127.0.0.1:{address}/stream1"})
                    bench.start()
                    try:
                        async with asyncio.timeout(5):
                            while bench.views["c120"].state != "offline":
                                await asyncio.sleep(0.02)
                        await asyncio.sleep(0.65)
                        self.assertEqual(redirected, 0)
                        self.assertEqual(attempts, 1)
                        self.assertEqual(bench.views["c120"].reason, reason)
                    finally:
                        await bench.stop()


class GateTest(unittest.IsolatedAsyncioTestCase):
    async def test_missing_or_incompatible_flags(self) -> None:
        import sys

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "private.json"
            marker = "example-secret"
            config.write_text(
                json.dumps({"wide": f"rtsp://{marker}@example.org/stream1"})
            )
            config.chmod(0o600)
            for args in (
                ["--port", f"rtsp://{marker}@127.0.0.1/stream1"],
                ["--live", str(config)],
                ["--allow-live-video"],
                ["--live", str(config), "--allow-live-video", "--check"],
                ["--live", str(config), "--allow-live-video"],
            ):
                async with asyncio.timeout(5):
                    process = await asyncio.create_subprocess_exec(
                        sys.executable,
                        "-m",
                        "apps.sensing.cameras",
                        *args,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    out, err = await process.communicate()
                    self.assertEqual(process.returncode, 2)
                    for private in [marker.encode(), b"rtsp:", str(config).encode()]:
                        self.assertNotIn(private, out + err)
