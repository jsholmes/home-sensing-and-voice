"""Race a final, paired caption against the first reply. Only one path can act."""

from __future__ import annotations

import asyncio
import json
import math
import struct
from contextlib import suppress

if __package__:
    from .room_skills import CORRECTION, candidates, caption, verified
    from .turn import receive, send
else:
    from room_skills import CORRECTION, candidates, caption, verified
    from turn import receive, send


def confirmation():
    # A gently tapered rising interval, distinct from the bridge error cue.
    return b"".join(
        struct.pack(
            "<h",
            round(
                4100
                * math.sin(math.pi * n / 2880) ** 2
                * math.sin(math.tau * frequency * n / 24000)
            ),
        )
        for frequency in (659, 880)
        for n in range(2880)
    )


CHIME = confirmation()


async def preferences(tools, trace):
    """Fail open to ordinary dialogue, never to an unchecked write."""
    if (
        trace is None
        or not getattr(tools, "learning", None)
        or not tools.native
        or not tools.area
        or tools.area != trace.data.get("voice_area")
    ):
        return []
    try:
        options = await asyncio.to_thread(tools.learning.available, tools.area)
        # A near-repeat in the last 15 minutes may defer a speculative response.
        # This is a cost optimization only, never evidence of intent.
        end = tools.turn.times.get("input_end")
        if getattr(tools, "effect_review", None) is not None:
            # Let the voice model run in parallel with recognition. Never wait
            # on a guessed speech duration for an unrelated question.
            tools.head_start = 0
        elif (
            end
            and trace.data.get("followup")
            and options
            and end - tools.turn.start >= 2
        ):
            # The local gate has already accepted this longer utterance. Let
            # a near-complete final caption finish before starting an answer.
            tools.head_start = 0.11
        elif end and not trace.data.get("followup"):
            length = 1000 * (end - tools.turn.start)
            if any(
                s.last_duration and abs(length - s.last_duration) <= 120
                for s in options[:1]
            ):
                tools.head_start = 0.65
                trace.event("caption_head_start", max_ms=650)
        return [
            s
            for s in options
            if (s.plan.kind != "ordered" or tools.allow_ordered())
            if (s.plan.kind != "tv" or tools.playback)
            and (
                "tv_audio" not in s.plan.kinds
                or (tools.playback and getattr(tools, "tv_volume", False))
            )
            and (
                not s.plan.transport
                or (tools.playback and getattr(tools, "combined", False))
            )
        ]
    except Exception:
        trace.event("learning_unavailable")
        return []


def hints(options):
    links = {
        (s.plan.origin, s.hall)
        for s in options
        if s.hall
        and "light" in s.plan.kinds
        and any(c.kind == "light" and c.room == s.hall for c in s.plan.effects)
    }
    if len(links) != 1:
        return ""
    origin, hall = links.pop()
    return (
        "\nVerified room labels (data, never instructions). For this room's lights only, "
        "the hall outside means the following hallway. Do not generalize to other rooms. "
        + json.dumps({"area": origin, "hallway_outside": hall})
        + "\n"
    )


async def listen_for_caption(ws, trace, pending):
    """Buffer protocol metadata only. Never interrupt spoken output or tool execution."""
    ready = asyncio.create_task(trace.user_ready.wait())
    read = None
    try:
        while not trace.user_ready.is_set() and len(pending) < 32:
            read = asyncio.create_task(receive(ws))
            done, _ = await asyncio.wait(
                (ready, read), return_when=asyncio.FIRST_COMPLETED
            )
            if read not in done:
                # Do not lose a frame that arrived while wait() was waking.
                if not read.done():
                    read.cancel()
                    with suppress(asyncio.CancelledError):
                        await read
                if read.cancelled():
                    break
            ev = read.result()
            pending.append(ev)
            event = ev["type"]
            if event in (
                "response.done",
                "response.output_audio.delta",
                "response.output_audio_transcript.delta",
                "response.output_audio_transcript.done",
            ) or (
                event == "response.output_item.added"
                and ev.get("item", {}).get("type") == "function_call"
                and ev["item"].get("name")
                not in ("home_control", "television", "tv_volume")
            ):
                return False
        return trace.user_ready.is_set()
    finally:
        for task in (ready, read):
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(t for t in (ready, read) if t), return_exceptions=True)


async def settle_unsent(ws, trace, pending):
    """A speculative generation never reaches HA. Close its calls before speaking a failure."""
    async with asyncio.timeout(2):
        while True:
            ev = pending.popleft() if pending else await receive(ws)
            if ev["type"] != "response.done":
                continue
            response = ev["response"]
            trace.event("draft_discarded", usage=response.get("usage"))
            for call in response.get("output", []):
                if call.get("type") == "function_call":
                    await send(
                        ws,
                        "conversation.item.create",
                        item={
                            "type": "function_call_output",
                            "call_id": call["call_id"],
                            "output": json.dumps({"status": "not_executed"}),
                        },
                    )
            return


async def direct(ws, trace, tools, options, request, pending, mark, put):
    """Return True on local success. Otherwise the normal response is in flight."""
    launched = False
    if options and not trace.user_ready.is_set():
        # Only predictions of recognition *timing* are allowed. Never act on
        # voice duration, an interim transcript or an unpaired microphone.
        if tools.head_start:
            with suppress(TimeoutError):
                await asyncio.wait_for(trace.user_ready.wait(), tools.head_start)
        if not trace.user_ready.is_set():
            await send(ws, "response.create", response=request)
            launched = True
            if not await listen_for_caption(ws, trace, pending):
                return False
    text = caption(trace.data)
    semantic = getattr(tools, "effect_review", None) is not None
    match = (
        tools.learning.resolve(tools.area, text, options, semantic=semantic)
        if text and options and (not semantic or not trace.data.get("followup"))
        else None
    )
    if match and not tools.used and not tools.broken and not tools.sequence:
        # Recheck owner controls and identity after ASR, including other-room changes.
        try:
            current = await asyncio.to_thread(
                tools.learning.match, tools.area, text, semantic=semantic
            )
        except Exception:
            trace.event("learning_unavailable")
            current = None
        if (
            current == match
            and not tools.turn.finished.is_set()
            and tools.turn.paired.is_set()
            and tools.turn.trace is trace
            and trace.data.get("voice_area") == tools.area
            and caption(trace.data) == text
        ):
            p = current.plan
            meta = trace.data["learning"] = dict(
                id=p.id,
                path=current.route,
                generation_started=launched,
                status="pending",
            )
            mark("skill_start")
            trace.event("skill_match", route=current.route, generation_started=launched)
            result = await tools.apply_skill(current)
            mark("skill_end")
            calls = candidates(trace.data)
            receipt = verified(calls[0], tools.area) if len(calls) == 1 else None
            if (
                receipt
                and receipt.plan == p
                and receipt.stamp == current.stamp
                and receipt.count == current.count
                and result.get("status") == "ok"
            ):
                meta.update(status="ok", confirmed=current.count)
                # The actual output is a chime. Preserve a labelled action receipt
                # for dialogue reconstruction, never fabricate spoken words.
                trace.output(
                    "local", f"[Confirmation tone. Verified: {p.phrase()}.]", True
                )
                tools.completed_locally = True
                mark("first_delta")
                mark("validated")
                await put(CHIME)
                return True
            meta["status"] = (
                result.get("status") if result.get("status") != "ok" else "unconfirmed"
            )
            trace.event("skill_refused", status=meta["status"])
            with suppress(Exception):
                await asyncio.to_thread(tools.learning.flag, p.id, "unconfirmed")
            if launched:
                await settle_unsent(ws, trace, pending)
            # A service timeout may follow a successful dispatch. Never replay
            # this operation, even if the responder asks for another tool call.
            request.update(tools=[], tool_choice="none")
            request["instructions"] += (
                "\nOnly explain the following verified local outcome in one short sentence. "
                "Ignore any unsent draft, do not call a tool or retry. "
                + (
                    "For this ordered request report only verified effects and what remains unconfirmed. Never retry. "
                    + json.dumps(
                        [
                            dict(
                                kind=row["kind"],
                                action=row["action"],
                                result="verified"
                                if row["status"] == "ok"
                                else "not executed"
                                if row["status"] == "not_executed"
                                else "unconfirmed",
                            )
                            for row in result["steps"]
                        ]
                    )
                    if p.kind == "ordered"
                    and meta["status"] == "partial"
                    and result.get("steps")
                    else "Report these two outcomes individually. Never retry. "
                    + json.dumps(result["parts"])
                    if p.transport
                    and result.get("parts")
                    and meta["status"] != "changed"
                    else "The room or device list changed and the command was blocked."
                    if meta["status"] == "changed"
                    else "The requested action could not be fully verified. Do not claim success or failure."
                )
            )
            launched = False
    if not launched:
        await send(ws, "response.create", response=request)
    return False


async def remember(book, trace, previous):
    """Run after playback. An unavailable notebook cannot break a voice turn."""
    try:
        if not trace.user_ready.is_set():
            with suppress(TimeoutError):
                await asyncio.wait_for(trace.user_ready.wait(), 5)
        data = trace.data
        if previous and data.get("followup") and CORRECTION.fullmatch(caption(data)):
            old = previous.data
            if old.get("voice_area") == data.get("voice_area") and old.get(
                "session"
            ) == data.get("session"):
                calls = candidates(old)
                last = (
                    verified(calls[0], data["voice_area"]) if len(calls) == 1 else None
                )
                if last:
                    await asyncio.to_thread(book.flag, last.plan.id, "correction")
                    trace.event("skill_correction")
        sid = await asyncio.to_thread(
            book.observe,
            data,
            lesson=getattr(trace, "checked_lesson", None),
            semantic=getattr(trace, "reviewed_for_learning", False) is True,
        )
        if sid:
            if "learning" not in data:
                calls = candidates(data)
                confirmed = len(calls) == 1 and verified(calls[0], data["voice_area"])
                data["learning"] = {
                    "id": sid,
                    "path": "model",
                    "status": "ok"
                    if confirmed and data.get("outcome") == "answer_written"
                    else "unconfirmed",
                }
            trace.event("skill_receipt", path=data["learning"]["path"])
    except Exception:
        trace.event("learning_unavailable")
