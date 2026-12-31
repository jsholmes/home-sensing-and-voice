"""Throwaway console fixture. Only synthetic data. Exits when its parent closes stdin."""

import array
import json
import math
import os
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from diagnostics import Journal, Record
from record_repair import record
from room_skills import Learning, Plan
from turn_console import Console, make_server
from turn_storage import write_audio


def tone(rate, seconds, pitch):
    return array.array(
        "h",
        (
            int(
                7000
                * math.sin(i * pitch * math.tau / rate)
                * math.sin(i * 9 / rate) ** 2
                * (0.72 + 0.28 * math.sin(i * 4.2 / rate))
            )
            for i in range(int(rate * seconds))
        ),
    ).tobytes()


def fixture(root):
    release = root / "release-aabbccdd"
    release.mkdir(mode=0o700)
    journal = Journal(
        root / "recent", hours=48, archive=root / "archive", record_audio=True
    )
    cfg = {
        "transcript_dir": str(journal.root),
        "transcript_archive": str(journal.archive.folder),
        "feedback_dir": str(root / "comments"),
        "learning_dir": str(root / "comments" / "learning"),
        "trace_hours": 48,
        "record_audio": True,
        "release": str(release),
        "voice": "Demo",
        "timezone": "UTC",
        "title": "Reading Room",
        "bridge": "Test Mac",
        "model": "demo-realtime",
        "asr": "demo-asr",
        "assessment_model": "demo-review",
        "bind": "127.0.0.1",
        "port": 9998,
        "started_at": datetime.now(UTC).isoformat(),
    }
    desk = Console(cfg)
    lessons = Learning(cfg["learning_dir"])
    sources = []
    questions = [
        "Did you turn on the reading lamp?",
        "Turn on the lamp by my chair.",
        "What time does the sun go down?",
        "What’s the forecast for the weekend?",
        "Is anything playing upstairs?",
        "Turn off the lights in the landing.",
        "Turn off the lights in the landing.",
        "Open the shades.",
        "",
        "What’s the date today?",
        "Try <svg onload=alert(1)> as plain text.",
        "Where is my fictional telescope?",
    ]
    log = ["ready", "sensor fetch unavailable"]
    for i, speech in enumerate(questions):
        age = (50 * 3600 if i == 11 else 25 * 3600 if i > 7 else 75) + 35 * i
        start = time.monotonic() - age
        row = Record(
            None,
            12 - i,
            "sample" if i < 6 else "second",
            start,
            "demo-realtime",
            "demo-asr",
            i not in (5, 11),
        )
        row.input(speech, "complete" if speech else "empty")
        answer = (
            "I sent the request, but I couldn’t confirm whether the lamp turned on."
            if not i
            else "This is a synthetic answer."
        )
        row.output("item", answer, True)
        if i in (0, 1, 3):
            name = "home_control" if i <= 1 else "home_status"
            for layer in ["model", "adapter"]:
                item = row.begin(
                    name,
                    {"action": "turn_on"} if i <= 1 else {"topic": "weather"},
                    layer,
                )
                row.end(item, {"status": "unconfirmed" if i <= 1 else "ok"})
                item.update(at_ms=2410, start_ms=2410, end_ms=2483)
        times = {
            "first_input": 1,
            "input_end": 1370,
            "paired": 1460,
            "submitted": 1480,
            "gate_start": 1481,
            "gate_keep": 1830,
            "lookup_start": 2410,
            "lookup_end": 2483,
            "first_delta": 2807,
            "first_write": 2902,
            "last_write": 3930,
        }
        row.finish(
            "answer_written",
            None,
            {k: start + v / 1000 for k, v in times.items()},
            True,
        )
        if i <= 6:
            flag = i in (0, 4)
            row.data["assessment"] = {
                "state": "complete",
                "finding": {
                    "verdict": "missed_capability" if flag else "fulfilled",
                    "capability": "lighting" if i <= 1 else "house",
                    "confidence": "high" if i <= 1 else "medium",
                    "evidence": "The command was unconfirmed. A status check was available but never used."
                    if flag
                    else "The reply matched the available evidence.",
                    "expected": "Check the lamp’s state before reporting uncertainty."
                    if flag
                    else "",
                    "test": "Simulate a delayed light update and verify that the agent reads the state without repeating the command."
                    if flag
                    else "",
                },
            }
            row.data["review_request"] = {
                "model": "demo-review",
                "available": {"demo": True},
                "current": {"request": speech, "reply": answer},
                "start_ms": 3940,
                "end_ms": 4860,
            }
        if not speech:
            row.data["assessment"] = {"state": "insufficient_input"}
        if i == 0:
            write_audio(
                journal.root,
                row.name,
                tone(16000, 1.37, 193),
                tone(24000, 2.75, 319),
                48,
            )
        if i in (5, 6, 7):
            p = (
                Plan("Reading Room", "shade", "open", ("Reading Room",))
                if i == 7
                else Plan("Reading Room", "light", "off", ("Landing",))
            )
            count = 3 if i == 7 else 1
            fast = i == 5
            row.data["user"]["source"] = "realtime"
            row.data.update(voice_area="Reading Room", followup_decision="KEEP")
            data = dict(
                status="ok",
                targets=count,
                confirmed=count,
                _binding="f" * 64,
                steps=[dict(**p.steps[0], confirmed=count, targets=count, sent=count)],
            )
            when = 1900 if fast else 3420 if i == 6 else 2850
            row.data["calls"] = [
                dict(
                    layer="adapter",
                    name="home_control",
                    state="returned",
                    arguments={"steps": p.steps},
                    result=data,
                    start_ms=when,
                    end_ms=when + 62,
                    at_ms=when,
                )
            ]
            row.data["times_ms"].update(first_write=when + 135, last_write=when + 520)
            if fast:
                row.data["learning"] = dict(
                    id=p.id, path="learned", generation_started=False, status="ok"
                )
            else:
                row.data["events"].append(
                    dict(event="response", usage={"total_tokens": 1425}, ms=when + 62)
                )
            sources.append(row.data)
        if age > 48 * 3600:
            journal.archive.save(row.name, row.data)
        else:
            journal.write(row.name, json.dumps(row.data))
        if i == 4:
            record(
                journal.root,
                row.data["id"],
                48,
                release="a" * 40,
                passed=12,
                state="deployed",
                note="Playback status now uses the requested room. A failed check leaves the state unknown.",
            )
        log.append(
            json.dumps(
                {
                    "type": "bridge_timing",
                    "sequence": 12 - i,
                    "ms": {k: v - 1370 for k, v in times.items()},
                    "result": "answer_written",
                }
            )
        )
    (release / "bridge.log").write_text("\n".join(log))
    for item in reversed(sources):
        lessons.observe(item)
    lessons.remember_hall("Reading Room", "Landing", sources[1]["id"])
    return desk


if __name__ == "__main__":
    os.umask(0o077)
    with (
        tempfile.TemporaryDirectory() as folder,
        make_server(fixture(Path(folder).resolve()), 0) as server,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        sys.stdin.read()
        server.shutdown()
