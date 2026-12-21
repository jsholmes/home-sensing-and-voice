import unittest
from unittest.mock import patch

from commission import APPS, HA, Stop, run


class Fixture:
    def __init__(self):
        self.apps = {}
        self.writes = []
        self.entries = []
        self.healthy = True
        self.backups = [{"type": "full", "date": "2026-01-01"}]
        self.pipelines = [{"name": "Default", "id": "first"}]

    def sup(self, url, **kw):
        if url == "/supervisor/info":
            return {"healthy": self.healthy}
        if url == "/host/info":
            return {"disk_free": 40}
        if url == "/backups":
            return {"backups": self.backups}
        if url == "/addons":
            return {"addons": list(self.apps.values())}
        slug, op = url.split("/")[-2:]
        if op == "info":
            return self.apps[slug].copy()
        self.writes.append(url)
        if op == "install":
            assert slug not in self.apps and url.startswith("/store/addons/")
            self.apps[slug] = dict(slug=slug, state="stopped", boot="manual")
        elif op == "options":
            self.apps[slug].update(kw["data"])
        elif op == "start":
            self.apps[slug]["state"] = "started"
        else:
            raise AssertionError(url)

    def call(self, kind, **kwargs):
        if kind == "assist_pipeline/pipeline/list":
            return {"preferred_pipeline": "first", "pipelines": self.pipelines.copy()}
        if kind == "assist_pipeline/pipeline/create":
            self.writes.append(kind)
            self.pipelines.append(kwargs)
            return kwargs
        if kind == "config_entries/get":
            return self.entries
        if kind == "config_entries/flow/progress":
            return [dict(handler="wyoming", flow_id=k, context=dict(source="hassio"))
                    for k in self.apps] + [dict(handler="wyoming", flow_id="foreign",
                                                context=dict(source="zeroconf"))]
        if kind == "config/entity_registry/list":
            return [dict(config_entry_id=k, entity_id=d + ".local_" + n) for k, (n, d) in APPS.items()]
        if kind in ("stt/engine/list", "tts/engine/list"):
            return {"providers": [dict(engine_id=d + ".local_" + n,
                                       supported_languages=["en" if d == "stt" else "en-US"])
                                  for n, d in APPS.values()]}
        raise AssertionError(kind)

    def flow(self, key, submit=False):
        title = APPS[key][0].title()
        if not submit:
            return dict(type="form", step_id="hassio_confirm",
                        description_placeholders={"addon": title})
        self.writes.append(key)
        self.entries.append(dict(title=title, source="hassio", state="loaded", entry_id=key))
        return {"type": "create_entry"}


class Tests(unittest.TestCase):
    def setUp(self):
        self.ha = Fixture()
        self.enterContext(patch("commission.time.sleep"))
        self.enterContext(patch("builtins.print"))

    def test_preview(self):
        run(self.ha, "Local")
        self.assertEqual(self.ha.writes, [])

    def test_repeat(self):
        run(self.ha, "Local", True)
        self.assertEqual(len(self.ha.entries), 2)
        self.assertEqual(self.ha.pipelines[1]["tts_language"], "en-US")
        self.assertEqual(self.ha.pipelines[1]["stt_engine"], "stt.local_whisper")
        self.assertEqual(self.ha.pipelines[0], {"name": "Default", "id": "first"})
        self.ha.writes.clear()
        run(self.ha, "Local", True)
        self.assertEqual(self.ha.writes, [])

    def test_preflight(self):
        self.ha.healthy = False
        with self.assertRaises(Stop):
            run(self.ha, "Local", True)
        self.ha.healthy = True
        self.ha.backups.clear()
        with self.assertRaises(Stop):
            run(self.ha, "Local", True)
        self.assertEqual(self.ha.writes, [])

    def test_conflict(self):
        with self.assertRaises(Stop):
            run(self.ha, "DEFAULT", True)
        self.assertEqual(self.ha.writes, [])

    def test_untrusted_engine(self):
        self.ha.entries.append(dict(title="Whisper", source="user"))
        with self.assertRaises(Stop):
            run(self.ha, "Local", True)
        self.assertEqual(len(self.ha.pipelines), 1)

    def test_plaintext(self):
        with self.assertRaises(Stop):
            HA("http://example.org", "dummy")

    def test_interrupted_install_resumes(self):
        self.ha.apps["core_whisper"] = dict(slug="core_whisper", state="stopped", boot="auto")
        run(self.ha, "Local", True)
        self.assertNotIn("/store/addons/core_whisper/install", self.ha.writes)
        self.assertIn("/addons/core_whisper/start", self.ha.writes)

    def test_transport(self):
        import json
        from websockets.sync.server import serve
        import threading

        def server(socket):
            socket.send('{"type":"auth_required"}')
            auth = json.loads(socket.recv(2))
            if auth != {"type": "auth", "access_token": "dummy"}:
                return
            socket.send('{"type":"auth_ok"}')
            request = json.loads(socket.recv(2))
            if request != dict(type="supervisor/api", endpoint="/addons", method="GET",
                               timeout=600, id=1):
                return
            socket.send('{"id":1,"type":"result","success":true,"result":{"addons":[]}}')

        with serve(server, "127.0.0.1", 0) as listener:
            thread = threading.Thread(target=listener.serve_forever, daemon=True)
            thread.start()
            try:
                ha = HA(f"http://127.0.0.1:{listener.socket.getsockname()[1]}", "dummy")
                try:
                    self.assertEqual(ha.sup("/addons"), {"addons": []})
                finally:
                    ha.sock.close()
            finally:
                listener.shutdown()
                thread.join(3)
