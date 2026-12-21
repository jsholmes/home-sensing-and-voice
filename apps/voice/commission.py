# /// script
# requires-python = ">=3.11"
# dependencies = ["websockets==16.0"]
# ///
"""Prepare a local English Assist pipeline on Home Assistant OS."""
import argparse
import getpass
import http.client
import json
import os
import re
import sys
import time
from typing import Any
from urllib.parse import urlsplit

from websockets.sync.client import connect

APPS = {"core_whisper": ("whisper", "stt"), "core_piper": ("piper", "tts")}


class Stop(Exception):
    """Actionable, sanitized reason to stop."""


class HA:
    def __init__(self, url: str, token: str):
        u = urlsplit(url)
        if (not u.hostname or u.username is not None or u.path not in ("", "/")
                or u.query or u.fragment or not (u.scheme == "https" or
                (u.scheme == "http" and u.hostname in ("127.0.0.1", "::1")))):
            raise Stop("Use a verified HTTPS origin or HTTP on a loopback tunnel.")
        self.origin = u
        self.token = token
        self.seq = 0
        self.sock = connect(("wss" if u.scheme == "https" else "ws") +
                            "://" + u.netloc + "/api/websocket",
                            proxy=None, max_size=16 * 1024 * 1024)
        if (self.sock.remote_address is None or
                json.loads(self.sock.recv(10))["type"] != "auth_required"):
            raise Stop("Unexpected HA greeting.")
        self.sock.send(json.dumps(dict(type="auth", access_token=token)))
        if json.loads(self.sock.recv(10))["type"] != "auth_ok":
            raise Stop("HA rejected authentication.")

    def call(self, kind: str, **data: Any) -> Any:
        self.seq += 1
        self.sock.send(json.dumps(dict(id=self.seq, type=kind, **data)))
        reply = json.loads(self.sock.recv(640))
        if reply.get("id") != self.seq or not reply.get("success"):
            raise Stop(f"{kind} failed. Check HA diagnostics before retrying.")
        return reply["result"]

    def sup(self, endpoint: str, **payload: Any) -> Any:
        return self.call("supervisor/api", endpoint=endpoint,
                         method="POST" if payload else "GET", timeout=600, **payload)

    def flow(self, ident: str, submit: bool = False) -> Any:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", ident):
            raise Stop("Invalid flow ID.")
        cls = http.client.HTTPSConnection if self.origin.scheme == "https" else http.client.HTTPConnection
        conn = cls(self.origin.hostname, self.origin.port, timeout=30)
        try:
            conn.request("POST" if submit else "GET", "/api/config/config_entries/flow/" + ident,
                         b"{}" if submit else None, {"Authorization": "Bearer " + self.token,
                                                     "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise Stop("Check the pending Wyoming integration in HA.")
            return json.load(response)
        finally:
            conn.close()


def ensure_engine(ha: HA, name: str, domain: str, discover: bool) -> str:
    deadline = time.monotonic() + 300
    submitted = False
    while time.monotonic() < deadline:
        entries = [e for e in ha.call("config_entries/get", domain="wyoming")
                   if e["title"].casefold() == name]
        if len(entries) > 1:
            raise Stop(f"Multiple {name} entries. Resolve manually.")
        if entries and entries[0]["source"] != "hassio":
            raise Stop(f"Existing {name} is not a Supervisor discovery. Review in HA.")
        if entries and entries[0]["state"] == "loaded":
            engines = [e["entity_id"] for e in ha.call("config/entity_registry/list")
                       if e.get("config_entry_id") == entries[0]["entry_id"]
                       and not e.get("disabled_by") and e["entity_id"].startswith(domain + ".")]
            if len(engines) == 1:
                return str(engines[0])
            if engines:
                raise Stop(f"Ambiguous {name} engines.")
        elif not entries and not discover:
            raise Stop("Missing Wyoming service for existing pipeline.")
        elif not entries and not submitted:
            matches = []
            for item in ha.call("config_entries/flow/progress"):
                if item["handler"] != "wyoming" or item["context"]["source"] != "hassio":
                    continue
                form = ha.flow(item["flow_id"])
                if (form.get("step_id") == "hassio_confirm" and form.get("type") == "form"
                        and form.get("description_placeholders", {}).get("addon", "").casefold() == name):
                    matches.append(item["flow_id"])
            if len(matches) > 1:
                raise Stop(f"Ambiguous {name} discoveries.")
            if matches:
                if ha.flow(matches[0], True)["type"] != "create_entry":
                    raise Stop(f"{name} not ready. Wait for model download and retry.")
                submitted = True
        time.sleep(3)
    raise Stop(f"No usable {name} engine after five minutes. Check Wyoming and app logs.")


def language(ha: HA, engine: str) -> str:
    domain = engine.split(".")[0]
    providers = ha.call(domain + "/engine/list", language="en", country="US")["providers"]
    for provider in providers:
        if provider["engine_id"] == engine and provider["supported_languages"]:
            return str(provider["supported_languages"][0])
    raise Stop(f"Selected {domain} engine does not advertise English.")


def run(ha: HA, name: str, apply: bool = False) -> None:
    state = ha.sup("/supervisor/info")
    disk = ha.sup("/host/info").get("disk_free")
    backups = ha.sup("/backups")["backups"]
    latest = max((b.get("date", "") for b in backups if b.get("type") == "full"), default="")
    installed = {a["slug"]: a for a in ha.sup("/addons")["addons"]}
    before = ha.call("assist_pipeline/pipeline/list")
    same = [p for p in before["pipelines"] if p["name"].casefold() == name.casefold()]
    print("Supervisor healthy:", state.get("healthy"), "Free GB:", disk,
          "Latest full backup:", latest or "none visible")
    for slug in APPS:
        print(slug, installed.get(slug, {}).get("state", "missing"))
    print("Matching pipelines:", len(same))
    if not apply:
        return
    if not state.get("healthy") or not latest or disk is None or disk < 5:
        raise Stop("Check Supervisor health, full backup and free space (5 GB pilot margin).")
    if same and (len(same) > 1 or not all(s in installed for s in APPS)
                 or same[0].get("conversation_engine") != "conversation.home_assistant"):
        raise Stop("Pipeline name conflict. Choose a fresh name.")
    if same:
        print("Checking existing pipeline without changes.")
    for slug in APPS:
        if slug not in installed:
            print("Installing", slug)
            ha.sup(f"/store/addons/{slug}/install", data={})
        info = ha.sup(f"/addons/{slug}/info")
        if same:
            if info["state"] != "started" or info["boot"] != "auto":
                raise Stop("Check existing pipeline and app state manually.")
            continue
        if info["boot"] != "auto":
            ha.sup(f"/addons/{slug}/options", data={"boot": "auto"})
        if info["state"] == "stopped":
            print("Starting", slug)
            ha.sup(f"/addons/{slug}/start", data={})
        elif info["state"] != "started":
            raise Stop(f"Unexpected state for {slug}. Check app and retry.")
    stt, tts = [ensure_engine(ha, *pair, discover=not same) for pair in APPS.values()]
    fields = dict(name=name, language="en", conversation_engine="conversation.home_assistant",
                  conversation_language="en", stt_engine=stt, stt_language=language(ha, stt),
                  tts_engine=tts, tts_language=language(ha, tts), tts_voice=None,
                  wake_word_entity=None, wake_word_id=None, prefer_local_intents=False)
    def matches(p: dict[str, Any]) -> bool:
        return all(p.get(k) == v for k, v in fields.items())
    current = ha.call("assist_pipeline/pipeline/list")
    if current != before:
        raise Stop("Pipeline list changed during setup. Review and rerun.")
    if same and not matches(same[0]):
        raise Stop("An existing pipeline differs. No pipeline overwritten.")
    if not same:
        ha.call("assist_pipeline/pipeline/create", **fields)
    after = ha.call("assist_pipeline/pipeline/list")
    if (after["preferred_pipeline"] != before["preferred_pipeline"]
            or sum(matches(p) for p in after["pipelines"]) != 1):
        raise Stop("Verify pipeline and default in HA.")
    for slug in APPS:
        info = ha.sup(f"/addons/{slug}/info")
        if info["state"] != "started" or info["boot"] != "auto":
            raise Stop(f"Verify {slug} startup in HA.")
    print("Local pipeline verified, default unchanged. Physical pairing and speech test remain.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--name", default="Local English")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-verified", action="store_true")
    args = parser.parse_args()
    if args.apply and not args.backup_verified:
        parser.error("Verify a restorable backup first and pass --backup-verified.")
    token = os.environ.pop("HA_TOKEN", "") or getpass.getpass("HA admin token: ")
    ha = HA(args.origin, token)
    try:
        run(ha, args.name, args.apply)
    finally:
        ha.sock.close()


if __name__ == "__main__":
    try:
        main()
    except Stop as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"{type(exc).__name__}. Check host, API version and app status. Changes may be partial.")
