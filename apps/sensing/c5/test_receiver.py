import http.client
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from .receiver import Server, Stream, candidate, handlers, load_nodes
from .score import Detector, decode


def point(t, moved=False):
    b = struct.pack("<53H", *([4095, 1] * 26 + [0]))
    if moved:
        b = b[:4] + struct.pack("<HH", 100, 100) + b[8:]
    return f"CSI {t} -55 {b.hex()}".encode()


class TestRadio(unittest.TestCase):
    def test_two_recurring_shapes_and_a_new_shape(self):
        d = Detector()
        for i in range(110):
            shape = [0.0, 1.0, 0.0] if i % 2 else [1.0, 0.0, 0.0]
            d.add((100000 * i, -50 - 5 * (i % 2), shape))
        self.assertLess(d.limit, 2)
        self.assertFalse(d.active)
        for i in range(110, 114):
            d.add((100000 * i, -50, [0.0, 0.0, 1.0]))
        self.assertTrue(d.active)

    def test_signed_and_motion(self):
        d = Detector()
        for i in range(104):
            row = decode(point(i * 100000))
            self.assertAlmostEqual(row[2][0], 0.2)
            d.add(row)
        self.assertTrue(d.limit)
        self.assertFalse(d.active)
        for i in range(104, 108):
            d.add(decode(point(i * 100000, True)))
        self.assertTrue(d.active)
        d.add(decode(point(13000000)))
        self.assertIsNone(d.limit)

    def test_stale_restart_empty_and_gap(self):
        feed = Stream()
        f = b"1 18 1 ota_0 0\n" + point(10000)
        feed.ingest(f, 123)
        self.assertEqual(feed.state(123)["age"], 0)
        with self.assertRaises(ValueError):
            feed.ingest(f, 124)
        feed.ingest(b"1 18 2 ota_0 0", 124)
        self.assertEqual(feed.state(124)["age"], 1)
        self.assertEqual(feed.state(124)["report_age"], 0)
        feed.ingest(b"1 18 4 ota_0 0", 125)
        self.assertFalse(feed.state(125)["h"])
        self.assertEqual(feed.state(125)["drops"], 1)
        feed.ingest(b"2 20 1 ota_1 1", 126)
        self.assertEqual(feed.state(126)["drops"], 0)
        self.assertTrue(feed.state(126)["pending"])

    def test_bad_frames(self):
        for body in [
            b"",
            b"bad",
            b"1 2 1 ota_0 0\nCSI 8 -64 ff",
            b"1 2 1 ota_0 0\n" + point(2) * 14,
        ]:
            with self.assertRaises(ValueError):
                Stream().ingest(body, 100)

    def test_roles_and_update(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)
            first, second = Stream(), Stream()
            other = p / "other"
            other.mkdir()
            node, view = handlers(
                {
                    b"Bearer demo": ("a", "A", first, p),
                    b"Bearer second": ("b", "B", second, other),
                },
                {"local"},
            )
            test = b"1 18 1 ota_0 0\n" + point(4)

            def request(handler, method, path, auth="", host="local", body=test):
                with Server(("127.0.0.1", 0), handler, ["127.0.0.1"]) as s:
                    t = threading.Thread(target=s.handle_request)
                    t.start()
                    c = http.client.HTTPConnection(*s.server_address, timeout=2)
                    c.request(
                        method,
                        path,
                        body,
                        {"Authorization": auth, "Host": host, "Connection": "close"},
                    )
                    r = c.getresponse()
                    r.read()
                    c.close()
                    t.join()
                    return r.status

            self.assertEqual(request(view, "GET", "/state", host="other"), 403)
            self.assertEqual(request(view, "GET", "/state"), 200)
            self.assertEqual(request(view, "GET", "/firmware"), 404)
            self.assertEqual(request(node, "GET", "/state"), 403)
            self.assertEqual(request(node, "POST", "/frame"), 403)
            self.assertEqual(request(node, "POST", "/frame", "Bearer demo"), 204)
            (p / "release").write_text("2")
            self.assertIsNone(candidate(p, 1))
            (p / "2.bin").write_bytes(b"synthetic")
            self.assertEqual(
                request(node, "POST", "/frame", "Bearer demo", body=b"1 18 2 ota_0 0"),
                200,
            )
            self.assertEqual(request(node, "GET", "/firmware"), 403)
            self.assertEqual(request(node, "GET", "/firmware", "Bearer demo"), 200)
            self.assertIsNone(candidate(p, 2))
            self.assertEqual(request(node, "POST", "/frame", "Bearer second"), 204)
            self.assertEqual((first.seq, second.seq), (2, 1))
            self.assertEqual(request(node, "GET", "/firmware", "Bearer second"), 404)
            self.assertEqual(request(node, "GET", "/rooms", "Bearer demo"), 403)
            self.assertEqual(request(view, "GET", "/rooms"), 200)

    def test_registry(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)
            (p / "token").write_text("a" * 64)
            self.assertEqual(len(load_nodes(p)), 1)
            other = p / "nodes" / "second"
            other.mkdir(parents=True)
            (p / "rooms.json").write_text('{"default":"A","second":"B"}')
            (other / "token").write_text("a" * 64)
            with self.assertRaises(ValueError):
                load_nodes(p)
            (other / "token").write_text("b" * 64)
            self.assertEqual(len(load_nodes(p)), 2)
            (p / "rooms.json").write_text('{"../":"no"}')
            with self.assertRaises(ValueError):
                load_nodes(p)
