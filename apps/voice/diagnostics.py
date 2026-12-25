"""Private turn records. PCM, if enabled, is separate from text and tool traces."""

import argparse
import asyncio
import http.client
import io
import json
import os
import re
import secrets
import sqlite3
import stat
import tempfile
import time
import wave
from collections import deque
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

TTL = 24 * 3600
FILENAME = re.compile(r"turn-(\d{16})-[a-f0-9]{16}\.json")
WAV_NAME = re.compile(r"turn-(\d{16})-[a-f0-9]{16}-(?:in|out)\.wav")
REPAIR_NAME = re.compile(r"turn-(\d{16})-[a-f0-9]{16}\.repair\.json")
PRIVATE_KEY = re.compile(
    r"(?i)(^|[_-])(api[_-]?key|key|authorization|cookie|credentials?|secret|password|passcode|token|pin|private[_-]?key)([_-]|$)"
)
SECRET = re.compile(
    r"(?i)\b(?:sk-[a-z0-9_-]{12,}|bearer\s+\S+|eyJ[\w-]+\.[\w-]+\.[\w-]+)"
    r"|(?:https?://)[^\s/@]+:[^\s/@]+@[^\s]+"
    r"|[?&](?:token|access_token|signature|api_key|auth|key)=[^&\s]+"
)


def scrub(value):
    if isinstance(value, dict):
        return {
            SECRET.sub("[redacted]", str(k)): (
                "[redacted]" if PRIVATE_KEY.search(str(k)) else scrub(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [scrub(x) for x in value]
    if isinstance(value, str):
        return SECRET.sub("[redacted]", value)
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return "[omitted]"


def private_root(name, create=False):
    folder = Path(name).expanduser()
    if not folder.is_absolute() or folder.resolve() != folder:
        raise ValueError("Use an absolute, non-symlink private directory")
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    s = folder.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise PermissionError("Transcript directory must be owner-only")
    return folder


def timestamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def transcribe_once(key, pcm, model):
    """Exceptional retry for a missing user transcript. No file, redirect or agent."""
    audio = io.BytesIO()
    with wave.open(audio, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(pcm)
    boundary = secrets.token_hex(24)
    form = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="turn.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
        + audio.getvalue()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    conn = http.client.HTTPSConnection("api.openai.com", timeout=8)
    try:
        conn.request(
            "POST",
            "/v1/audio/transcriptions",
            form,
            {
                "Authorization": "Bearer " + key,
                "Content-Type": "multipart/form-data; boundary=" + boundary,
            },
        )
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Transcription failed")
        result = json.loads(response.read(65536))["text"]
        if not isinstance(result, str):
            raise TypeError("Invalid transcript")
        return result
    finally:
        conn.close()


async def complete_input(record, key, pcm):
    """In parallel with the answer. Never feed a retry into a command parser."""
    try:
        with suppress(TimeoutError):
            await asyncio.wait_for(record.user_ready.wait(), 5)
        state = record.data["user"]["state"]
        if state in ("complete", "not_submitted") or not pcm:
            return
        record.event("transcription_retry", reason=state)
        text = await asyncio.to_thread(
            transcribe_once, key, pcm, record.data["user"]["model"]
        )
        record.input(text, "complete" if text.strip() else "empty", "backup")
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError) as exc:
        record.input("", "failed", "backup")
        record.event("transcription_failed", error=type(exc).__name__)
    finally:
        pcm.clear()


def files(folder, *, sweep=False, hours=24):
    if type(hours) is not int or not 1 <= hours <= 48:
        raise ValueError("Invalid trace retention")
    cutoff = int((time.time() - hours * 3600) * 1_000_000)
    for path in folder.iterdir():
        match = FILENAME.fullmatch(path.name)
        if not match:
            sidecar = WAV_NAME.fullmatch(path.name) or REPAIR_NAME.fullmatch(path.name)
            if sweep and sidecar and int(sidecar[1]) <= cutoff and not path.is_dir():
                path.unlink(missing_ok=True)
            if (
                sweep
                and re.fullmatch(r"\.pending-[a-z0-9_]{8}", path.name)
                and path.lstat().st_mtime < time.time() - 120
            ):
                path.unlink(missing_ok=True)
            continue
        if int(match[1]) <= cutoff:
            if sweep and not path.is_dir():
                path.unlink(missing_ok=True)
            continue
        if not path.is_symlink() and path.is_file():
            yield path


class Journal:
    """One atomic file per turn, including late ASR results. Bounded, coalesced I/O."""

    def __init__(self, folder, *, hours=24, archive=None, record_audio=False):
        self.root = private_root(folder, create=True)
        self.hours = hours
        self.record_audio = record_audio is True
        self.archive = None
        self.pending = {}
        self.receipts = {}
        self.worker = None
        self.timer = None
        self.closed = False
        recent = list(files(self.root, sweep=True, hours=hours))
        if archive:
            if __package__:
                from .review_turns import private_json
                from .turn_storage import Archive
            else:
                from review_turns import private_json
                from turn_storage import Archive
            if Path(archive) == self.root:
                raise ValueError("Use separate storage for transcripts")
            self.archive = Archive(archive)
            for path in recent:
                try:
                    self.archive.save(path.name, private_json(path))
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    AttributeError,
                    KeyError,
                    RecursionError,
                ) as exc:
                    print("private import skipped", type(exc).__name__, flush=True)

    async def audio(self, trace, mic, reply):
        try:
            if not self.record_audio:
                return
            if __package__:
                from .turn_storage import accepted, write_audio
            else:
                from turn_storage import accepted, write_audio
            if accepted(trace.data) and trace.name.endswith(
                "-" + trace.data["id"] + ".json"
            ):
                await asyncio.to_thread(
                    write_audio, self.root, trace.name, mic, reply, self.hours
                )
        except (OSError, ValueError, TypeError, wave.Error) as exc:
            trace.event("recording_failed", error=type(exc).__name__)
        finally:
            mic.clear()
            reply.clear()

    def start(self):
        if not self.timer and not self.closed:
            self.timer = asyncio.get_running_loop().call_later(60, self.sweep)

    def sweep(self):
        self.timer = None
        self.schedule(None, None)
        self.start()

    def schedule(self, name, record):
        if self.closed:
            return
        self.start()
        self.pending[name] = record
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self.flush())

    async def mark_review(self, name, data):
        """Acknowledge only an atomic save that included this turn's flag."""
        if self.closed or name in self.receipts:
            return False
        receipt = asyncio.get_running_loop().create_future()
        self.receipts[name] = receipt
        data["review_requested"] = True
        self.schedule(name, data)
        try:
            return await asyncio.wait_for(receipt, 0.75)
        except TimeoutError:
            return False
        finally:
            self.receipts.pop(name, None)

    async def flush(self):
        while self.pending:
            key = next(iter(self.pending))
            record = self.pending.pop(key)
            receipt = self.receipts.get(key)
            saved = False
            try:
                raw = (
                    None
                    if record is None
                    else json.dumps(
                        scrub(record), ensure_ascii=False, allow_nan=False, indent=2
                    )
                )
                await asyncio.to_thread(self.write, key, raw)
                saved = True
            except (
                OSError,
                ValueError,
                TypeError,
                RecursionError,
                sqlite3.Error,
            ) as exc:
                print("private trace unavailable", type(exc).__name__, flush=True)
            finally:
                if receipt is not None and not receipt.done():
                    receipt.set_result(saved)

    def write(self, name, text):
        folder = private_root(self.root)
        if name is None:
            list(files(folder, sweep=True, hours=self.hours))
            return
        match = FILENAME.fullmatch(name)
        if not match or int(match[1]) <= (time.time() - self.hours * 3600) * 1e6:
            raise ValueError("invalid trace path")
        data = json.loads(text)
        if data.get("followup_decision", "KEEP") != "KEEP" or data.get("outcome") in {
            "ignored_followup",
            "denied",
        }:
            data.update(user={"text": "", "state": "withheld"}, assistant=[], calls=[])
            text = json.dumps(data, ensure_ascii=False, indent=2)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".pending-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, folder / name)
        finally:
            Path(tmp).unlink(missing_ok=True)
        if self.archive:
            self.archive.save(name, data)

    async def close(self):
        self.closed = True
        if self.timer:
            self.timer.cancel()
        if self.worker:
            await self.worker


class Record:
    """A text-only projection of one paired turn. Event IDs correlate late results."""

    def __init__(self, journal, sequence, session, start, model, asr, followup=False):
        self.journal = journal
        self.start = start
        self.user_ready = asyncio.Event()
        self.wall = time.time() - (time.monotonic() - start)
        uid = secrets.token_hex(8)
        self.name = f"turn-{int(self.wall * 1_000_000):016d}-{uid}.json"
        self.data = dict(
            version=1,
            sequence=sequence,
            id=uid,
            session=session,
            followup=followup,
            model=model,
            started=datetime.fromtimestamp(self.wall, UTC).isoformat(),
            user={"text": "", "state": "pending", "model": asr},
            assistant=[],
            calls=[],
            outcome="pending",
            events=[],
        )
        self.call_index = {}
        self.parts = {}
        self.event("paired")

    def ms(self):
        return round((time.monotonic() - self.start) * 1000, 1)

    def save(self):
        if self.journal:
            self.journal.schedule(self.name, self.data)

    def event(self, name, **values):
        self.data["events"].append({"ms": self.ms(), "event": name, **values})
        self.save()

    def input(self, text, state, source=None):
        user = self.data["user"]
        if user["state"] == "complete":
            return
        if state == "partial":
            user["text"] += text
        elif text:
            user["text"] = text
        user.update(state=state, ms=self.ms())
        if source:
            user["source"] = source
        if state != "partial":
            self.user_ready.set()
            self.save()

    def output(self, key, text, final):
        if key not in self.parts:
            part = dict(text="", state="partial", start_ms=self.ms())
            self.parts[key] = part
            self.data["assistant"].append(part)
        part = self.parts[key]
        if final:
            part.update(text=text or part["text"], state="complete", end_ms=self.ms())
            self.save()
        elif part["state"] != "complete":
            part["text"] += text

    def note(self, event):
        kind = event["type"]
        if kind in (
            "response.output_audio_transcript.delta",
            "response.output_audio_transcript.done",
        ):
            self.output(
                (event["item_id"], event.get("content_index", 0)),
                event.get("delta", event.get("transcript", "")),
                kind.endswith(".done"),
            )
        elif (
            kind == "response.output_item.added"
            and event["item"]["type"] == "function_call"
        ):
            item = event["item"]
            if item.get("call_id"):
                self.declare(item)
        elif kind.startswith("response.function_call_arguments."):
            call = self.call_index.get(event.get("call_id"))
            if call and call["state"] == "proposed":
                prev = call.get("arguments")
                if "arguments" in event:
                    call["arguments"] = event["arguments"]
                elif prev is None or isinstance(prev, str):
                    call["arguments"] = (prev or "") + event.get("delta", "")
        elif kind == "response.done":
            response = event["response"]
            self.event(
                "response", status=response.get("status"), usage=response.get("usage")
            )
            for i, item in enumerate(response.get("output", [])):
                if item.get("type") == "function_call":
                    self.declare(item)
                for j, part in enumerate(item.get("content", [])):
                    if isinstance(part.get("transcript"), str):
                        self.output(
                            (item.get("id", (response.get("id"), i)), j),
                            part["transcript"],
                            True,
                        )

    def declare(self, item):
        tag = item.get("call_id")
        raw = item.get("arguments", "")
        try:
            args = json.loads(raw) if raw else None
        except (TypeError, ValueError, RecursionError):
            args = raw
        call = self.call_index.get(tag)
        if call is None:
            call = dict(
                layer="model",
                call_id=tag,
                name=item.get("name"),
                at_ms=self.ms(),
                state="proposed",
            )
            self.data["calls"].append(call)
            if tag:
                self.call_index[tag] = call
        call["arguments"] = args
        self.save()
        return call

    def begin(self, name, args, layer, tag=None):
        call = self.call_index.get(tag) if tag else None
        if call is None:
            call = dict(layer=layer, name=name, arguments=args, at_ms=self.ms())
            self.data["calls"].append(call)
        call.update(state="running", start_ms=self.ms())
        self.save()
        return call

    def end(self, call, result, state="returned"):
        if call["state"] != "running":
            return
        call.update(state=state, result=result, end_ms=self.ms())
        self.save()

    def finish(self, outcome, failure, times, reused):
        for call in self.data["calls"]:
            if call["state"] in ("proposed", "running"):
                state = (
                    "not_executed"
                    if call["state"] == "proposed"
                    else (
                        "interrupted"
                        if outcome in ("aborted", "interrupted")
                        else "failed"
                    )
                )
                call.update(state=state, end_ms=self.ms())
        self.data.update(
            outcome=outcome,
            finished=timestamp(),
            failure=failure,
            times_ms={k: round(1000 * (v - self.start), 1) for k, v in times.items()},
            socket_reused=reused,
        )
        self.save()


class Dialog:
    """Short-lived context for reconnects. Never replay a previous tool request."""

    def __init__(self, seconds, journal, recover):
        self.seconds = seconds
        self.journal = journal
        self.recover = recover
        self.timer = None
        self.reset()

    def reset(self):
        if self.timer:
            self.timer.cancel()
        self.timer = None
        self.id = secrets.token_hex(8)
        self.recent = deque(maxlen=6)

    def add(self, sequence, start, model, asr, followup=False):
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(self.seconds, self.reset)
        record = Record(self.journal, sequence, self.id, start, model, asr, followup)
        self.recent.append(record)
        return record

    async def background(self, record):
        if not self.recover or len(self.recent) < 2 or self.recent[-1] is not record:
            return None
        prior = [
            row
            for row in list(self.recent)[:-1]
            if row.data["outcome"] != "ignored_followup"
            and row.data.get("followup_decision", "KEEP") == "KEEP"
        ]
        if not prior:
            return None
        if not prior[-1].user_ready.is_set():
            try:
                await asyncio.wait_for(prior[-1].user_ready.wait(), 0.35)
            except TimeoutError:
                pass
        result = []
        for old in prior:
            x = old.data
            u = x["user"]
            row = {"outcome": x["outcome"]}
            if u["state"] == "complete" and u["text"]:
                row["earlier_speech"] = u["text"][:1000]
            # Project only the public search terms/title. No service payload,
            # playback URI, call ID, action or function-call object is replayed.
            for call in x["calls"]:
                if call["layer"] == "catalog" and call["name"] == "catalog.find":
                    row["music_search_terms"] = call["arguments"]["query"][:100]
                    title = (call.get("result") or {}).get("title")
                    if title:
                        row["verified_title"] = title[:150]
            if "earlier_speech" not in row and "music_search_terms" not in row:
                continue
            if x["outcome"] == "answer_written":
                row["earlier_reply"] = " ".join(
                    s["text"] for s in x["assistant"] if s["state"] == "complete"
                )[:1000]
            else:
                row["previous_action"] = (
                    "uncertain"
                    if any(c["layer"] == "adapter" for c in x["calls"])
                    else "no result"
                )
            result.append(row)
        if not result:
            return None
        record.event("restored_context", turns=len(result))
        return json.dumps(scrub(result), ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(
        description="Read the private local voice transcript."
    )
    parser.add_argument("folder")
    parser.add_argument("--hours", type=int, choices=range(1, 49), default=24)
    parser.add_argument("--last", type=int, default=8)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    root = private_root(args.folder)
    for path in sorted(files(root, hours=args.hours))[-max(1, args.last) :]:
        try:
            d = json.loads(path.read_text())
        except FileNotFoundError:
            continue
        if args.json:
            print(json.dumps(d, ensure_ascii=False))
            continue
        print(
            "\n",
            datetime.fromisoformat(d["started"])
            .astimezone()
            .strftime("%b %d %H:%M:%S"),
            "·",
            d["id"],
            "·",
            d["outcome"],
            "·",
            "follow-up" if d["followup"] else "wake",
        )
        print(
            "You", json.dumps(d["user"]["text"], ensure_ascii=False), d["user"]["state"]
        )
        for call in d["calls"]:
            print(" ", json.dumps(call, ensure_ascii=False))
        for part in d["assistant"]:
            print("Jarvis", json.dumps(part["text"], ensure_ascii=False), part["state"])


if __name__ == "__main__":
    main()
