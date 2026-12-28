"""Offline bench acceptance with synthetic devices and a tiny RTSP/TCP peer."""

import asyncio
import json
import re
import struct
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av
from PIL import Image

from apps.sensing.cameras.__main__ import serve
from apps.sensing.cameras.bench import Bench, View, configuration


class CameraTest(unittest.TestCase):
    def test_private_config(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sources.json"
            good = "rtsp://user:pass@192.168.1.20:554/stream1"
            path.write_text(json.dumps({"wide": good}))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                configuration(path)
            path.chmod(0o600)
            self.assertEqual(configuration(path), {"wide": good})
            for url in (
                "file:///tmp/source",
                "rtsp://a@b@127.0.0.1/demo",
                "rtsp://example.org/foo",
                "rtsp://8.8.8.8/feed",
                "rtsp://192.168.1.2:65536/foo",
                "rtsp://127.0.0.1/feed\n",
                None,
            ):
                path.write_text(json.dumps({"wide": url}))
                with self.assertRaises(ValueError):
                    configuration(path)
            path.write_text('{"wide":"rtsp://127.0.0.1/1","wide":"rtsp://127.0.0.1/2"}')
            with self.assertRaises(ValueError):
                configuration(path)
            for cfg in ({}, {"wide": good, "tele": good}, {"other": good}):
                path.write_text(json.dumps(cfg))
                with self.assertRaises(ValueError):
                    configuration(path)

    def test_accuracy_and_bounded_history(self) -> None:
        v = View("wide", 10)
        v.switch("online", 10)
        for i in range(21):
            v.accept(10 + i / 10, 320, 240, i, b"jpeg")
        info = v.snapshot(12.125)
        self.assertEqual(
            (info["fps"], info["decode_p95_ms"], info["age_ms"]), (10, 19, 125)
        )
        v.switch("offline", 13)
        self.assertFalse(v.image)
        self.assertIsNone(v.snapshot(15)["fps"])
        self.assertEqual(v.snapshot(15)["outage_s"], 3)
        v.switch("online", 17)
        self.assertEqual(v.snapshot(17)["recovery_ms"], 5000)
        for i in range(300):
            v.switch("paused", 18 + i)
            v.switch("connecting", 18 + i)
        self.assertLessEqual(len(v.history), 256)

    def test_buffering_and_source_timing(self) -> None:
        view = View("e331", 0)
        view.switch("offline", 1)
        self.assertEqual(view.outages, 0)
        view.accept(2, 0, 0, 99, b"", 0, 500)
        self.assertIsNone(view.last)
        view.accept(2.5, 320, 240, 1, b"new", 2, 500, 0)
        view.switch("online", 2.5)
        view.accept(3, 320, 240, 2, b"", 1, 500, 0.5)
        self.assertEqual(view.pts_status, "advancing")
        sample = view.snapshot(3)
        self.assertEqual(sample["decode_calls"], 3)
        self.assertEqual(sample["decode_p95_ms"], 99)
        self.assertEqual(sample["frames"], 3)
        self.assertEqual(sample["video_kbps"], 8)
        self.assertEqual(sample["reconnects"], 0)
        for now, pts in [(3.1, 0.5), (4, 0.25), (7, 0.7)]:
            view.accept(now, 320, 240, 3, b"", pts=pts)
            self.assertEqual(view.pts_status, "discontinuity")
        view.accept(7.1, 320, 240, 1, b"", pts=None)
        self.assertEqual(view.pts_status, "discontinuity")
        view.switch("paused", 8)
        self.assertEqual(view.pts_status, "unknown")

    def test_failed_attempt_does_not_skew_recovery(self) -> None:
        b = Bench()
        v = b.views["wide"]
        b.fail(v, TimeoutError())
        v.accept(1, 0, 0, 150, b"", 0)
        b.fail(v, TimeoutError())
        for i in range(11):
            v.accept(3 + i / 10, 320, 240, 1, b"preview")
            v.switch("online", 3 + i / 10)
        sample = v.snapshot(4)
        self.assertEqual((sample["fps"], sample["decode_p95_ms"]), (10, 1))

    def test_stale_frame_cleared(self) -> None:
        b = Bench()
        v = b.views["wide"]
        v.accept(b.started, 320, 240, 3, b"old")
        b.switch(v, "online")
        with patch("time.monotonic", return_value=b.started + 2.0):
            b.snapshot()
        self.assertEqual((v.state, v.image), ("offline", b""))


async def request(
    port: int, path: str, token: str = "demo", method: str = "GET", extra: str = ""
) -> tuple[int, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        (
            f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Bench: {token}\r\n{extra}\r\n"
        ).encode()
    )
    await writer.drain()
    data = await reader.read()
    writer.close()
    await writer.wait_closed()
    head, body = data.split(b"\r\n\r\n", 1)
    assert b"Cache-Control: no-store" in head
    return int(head.split()[1]), body


def nals() -> list[bytes]:
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = 160, 96
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 10)
    encoder.options = {"preset": "ultrafast", "tune": "zerolatency", "g": "1"}
    frame = av.VideoFrame.from_image(Image.new("RGB", (160, 96), "#e08040"))
    packet = bytes(encoder.encode(frame)[0])
    return [nal for nal in re.split(b"\x00\x00\x00?\x01", packet) if nal]


class CameraHTTPTest(unittest.IsolatedAsyncioTestCase):
    async def test_synthetic_recovery(self) -> None:
        b = Bench()
        async with asyncio.timeout(25), serve(b) as (port, _):
            self.assertEqual((await request(port, "/"))[0], 200)
            self.assertEqual((await request(port, "/status", "bad"))[0], 403)
            self.assertEqual(
                (
                    await request(
                        port, "/status", extra="Origin: https://example.org\r\n"
                    )
                )[0],
                403,
            )
            self.assertEqual(
                (await request(port, "/status", extra="Host: other\r\n"))[0], 403
            )
            self.assertEqual((await request(port, "/../requirements.in"))[0], 404)
            self.assertEqual((await request(port, "/control/pause"))[0], 404)
            while not all(v.state == "online" for v in b.views.values()):
                await asyncio.sleep(0.1)
            images = [(await request(port, "/frame/" + k))[1] for k in b.views]
            self.assertEqual(len(set(images)), 4)
            self.assertTrue(all(i.startswith(b"\xff\xd8") for i in images))
            self.assertEqual(
                (await request(port, "/control/c246d", method="POST"))[0], 204
            )
            self.assertFalse(await b.control("all"))
            while b.views["wide"].state != "offline":
                await asyncio.sleep(0.05)
            self.assertEqual((await request(port, "/frame/wide"))[0], 204)
            self.assertEqual((await request(port, "/frame/c120"))[0], 200)
            assert b.exercise
            await b.exercise
            report = json.loads((await request(port, "/report"))[1])
            self.assertEqual(report["recovery_test"]["status"], "passed")
            self.assertEqual([v["outages"] for v in report["views"]], [0, 0, 1, 1])
            self.assertFalse(report["recording"])
            self.assertTrue(await b.control("pause"))
            self.assertFalse(b.processes)
            self.assertTrue(all(not v.image for v in b.views.values()))
            self.assertTrue(await b.control("resume"))
            while not all(v.image for v in b.views.values()):
                await asyncio.sleep(0.05)
        self.assertFalse(b.processes)

    async def test_shutdown_rejects_pending_resume(self) -> None:
        b = Bench()
        stopping = asyncio.Event()
        release = asyncio.Event()
        stop = b.stop

        async def delayed_stop() -> None:
            await stop()
            stopping.set()
            await release.wait()

        async def finish(writer: asyncio.StreamWriter) -> None:
            await stopping.wait()
            writer.write(b"\r\n")
            await writer.drain()
            release.set()

        async with asyncio.timeout(5):
            try:
                with (
                    patch.object(b, "stop", delayed_stop),
                    patch.object(b, "start") as start,
                ):
                    async with serve(b) as (port, _):
                        reader, writer = await asyncio.open_connection(
                            "127.0.0.1", port
                        )
                        writer.write(
                            (
                                f"POST /control/resume HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Bench: demo\r\n"
                            ).encode()
                        )
                        await writer.drain()
                        task = asyncio.create_task(finish(writer))
                    await task
                    result = await reader.read()
                    writer.close()
                    await writer.wait_closed()
                    self.assertNotIn(b" 204 ", result)
                    start.assert_called_once()
            finally:
                await stop()

    async def test_preview_expires_independently(self) -> None:
        b = Bench()
        with patch.object(b, "start"):
            async with serve(b) as (port, _):
                v = b.views["wide"]
                v.accept(b.started - 3, 320, 240, 1, b"stale")
                b.switch(v, "online")
                v.accept(b.started, 320, 240, 1, b"")
                self.assertEqual((await request(port, "/frame/wide"))[0], 204)
                for _ in range(2):
                    v.accept(b.started, 320, 240, 1, b"preview", pts=1)
                self.assertEqual((await request(port, "/frame/wide"))[0], 204)

    async def test_rtsp_loopback(self) -> None:
        units = nals()
        plays = 0
        setups: list[bytes] = []

        async def camera(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            nonlocal plays
            try:
                while True:
                    header = await reader.readuntil(b"\r\n\r\n")
                    seq = header.split(b"CSeq: ")[1].split(b"\r")[0].decode()
                    method = header.split()[0]
                    response = f"RTSP/1.0 200 OK\r\nCSeq: {seq}\r\n"
                    body = ""
                    if method == b"OPTIONS":
                        response += "Public: OPTIONS, DESCRIBE, SETUP, PLAY\r\n"
                    if method == b"DESCRIBE":
                        body = (
                            "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=demo\r\nt=0 0\r\n"
                            "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
                            "a=fmtp:96 packetization-mode=1\r\na=control:trackID=0\r\n"
                        )
                        body += "m=audio 0 RTP/AVP 0\r\na=control:trackID=1\r\n"
                        response += f"Content-Type: application/sdp\r\nContent-Length: {len(body)}\r\n"
                    if method == b"SETUP":
                        setups.append(header.split()[1].split(b"/")[-1])
                        response += "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n"
                    if method in (b"SETUP", b"PLAY"):
                        response += "Session: abc123\r\n"
                    writer.write((response + "\r\n" + body).encode())
                    await writer.drain()
                    if method == b"PLAY":
                        break
                plays += 1
                for i in range(100):
                    for j, nal in enumerate(units):
                        rtp = (
                            struct.pack(
                                "!BBHII",
                                128,
                                96 + (128 if j == len(units) - 1 else 0),
                                i * len(units) + j,
                                9000 * i,
                                1,
                            )
                            + nal
                        )
                        writer.write(struct.pack("!BBH", 36, 0, len(rtp)) + rtp)
                    await writer.drain()
                    await asyncio.sleep(0.04)
                    if i == 52 and plays == 1:
                        return
            except (OSError, EOFError):
                pass
            finally:
                writer.close()

        peer = await asyncio.start_server(camera, "127.0.0.1", 0)
        address = peer.sockets[0].getsockname()[1]
        b = Bench(
            {"e331": f"rtsp://sample:private@127.0.0.1:{address}/Preview_01_main"}
        )
        async with asyncio.timeout(20), peer, serve(b) as (port, token):
            self.assertEqual((await request(port, "/report"))[0], 403)
            self.assertFalse(await b.control("all"))
            v = b.views["e331"]
            while not v.image:
                await asyncio.sleep(0.05)
            self.assertEqual(v.size, (160, 96))
            self.assertIsNotNone(v.preview_ms)
            self.assertEqual((await request(port, "/frame/e331", token))[0], 200)
            while v.recovery is None:
                await asyncio.sleep(0.05)
            self.assertGreaterEqual(plays, 2)
            self.assertEqual(set(setups), {b"trackID=0"})
            report = (await request(port, "/report", token))[1]
            for private in [
                b"rtsp:",
                b"private",
                b"127.0.0.1",
                b"sample",
                b"jpeg",
                b"base64",
                token.encode(),
            ]:
                self.assertNotIn(private, report)
