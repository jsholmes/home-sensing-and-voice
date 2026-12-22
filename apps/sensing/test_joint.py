import asyncio
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from apps.sensing.replay import at
from apps.sensing.service import serve
from apps.voice import diary
from apps.voice.facts import lookup_fact


async def request(port: int, verb: str, path: str) -> tuple[int, bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(f"{verb} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
        await writer.drain()
        head, body = (await reader.read()).split(b"\r\n\r\n", 1)
        return int(head.split()[1]), body
    finally:
        writer.close()
        await writer.wait_closed()


async def read_private(port: int, stamp: str = "10:35:00") -> str:
    return await diary.answer(
        port, authorized=True, private=True, clock=lambda: at(stamp)
    )


class JointTest(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_offline_and_non_diary_facts(self) -> None:
        async with serve(at("10:39:00")) as port:
            self.assertIn("10:38:58", await read_private(port, "10:39:00"))
        self.assertEqual(await read_private(port), diary.UNAVAILABLE)
        self.assertEqual(lookup_fact({}, {"kind": "local_time"}, now=0).status, "ok")

    async def test_anonymous_read_only_routes(self) -> None:
        async with serve(at("10:35:00")) as port:
            for verb, url, expected in (
                ("POST", "/v1/sleep/current?site=demo", 405),
                ("DELETE", "/v1/status", 405),
                ("GET", "/v1/sleep/current?site=other", 404),
                ("GET", "/v1/context?site=demo&room=a&room=b", 400),
                ("GET", "/v1/context?site=demo&room=b", 200),
            ):
                code, body = await request(port, verb, url)
                self.assertEqual(code, expected)
                if code == 200:
                    self.assertEqual(json.loads(body)["occupancy"], "occupied")
            code, body = await request(port, "GET", "/v1/status")
            self.assertEqual(code, 200)
            self.assertEqual(
                [r["occupancy"] for r in json.loads(body)], ["unknown", "occupied"]
            )

    async def test_authorization_and_output_before_fetch(self) -> None:
        with patch.object(diary, "fetch") as fetch:
            for args in (
                {},
                {"private": True},
                {"authorized": True},
                {"authorized": 1, "private": True},
            ):
                self.assertEqual(await diary.answer(1, **args), diary.PRIVATE)
            fetch.assert_not_called()

    async def test_expiry_checked_at_consumption_and_future_rejected(self) -> None:
        async with serve(at("10:35:00")) as port:
            fresh = await read_private(port)
            self.assertIn("30 to 33 minutes", fresh)
            self.assertIn("assuming", fresh)
            stale = await read_private(port, "10:35:08")
            self.assertIn("10:34:58", stale)
            self.assertNotIn("minutes", stale)
            self.assertEqual(await read_private(port, "10:34:59"), diary.UNAVAILABLE)

    async def test_slow_malformed_oversized_or_redirected_peer(self) -> None:
        async def broken(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            try:
                await reader.readuntil(b"\r\n\r\n")
                writer.write(payload)
                await writer.drain()
                await reader.read()
            finally:
                writer.close()

        for payload in (
            b"",
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}",
            b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: /test\r\n\r\n",
        ):
            server = await asyncio.start_server(broken, "127.0.0.1", 0)
            async with server:
                port = server.sockets[0].getsockname()[1]
                self.assertEqual(
                    await asyncio.wait_for(read_private(port), 2), diary.UNAVAILABLE
                )


class IndependentStart(unittest.TestCase):
    def test_either_app_imports_without_its_peer(self) -> None:
        for module, peer in (
            ("apps.voice.diary", "apps.sensing"),
            ("apps.sensing.service", "apps.voice"),
        ):
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    f"import sys\nsys.modules[{peer!r}]=None\nimport {module}",
                ],
                check=True,
                timeout=10,
            )
