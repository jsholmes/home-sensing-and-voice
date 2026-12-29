"""Read a bounded operator-selected snapshot for one paired request."""

import asyncio
import json
import os
import re
import stat
import time
from pathlib import Path

SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 '-]{0,47}")
LIMIT = 2048


async def snapshot(execute, policy):
    """A slow local filesystem must not block the voice pipeline."""
    try:
        async with asyncio.timeout(0.1):
            return await execute(read_rooms, Path("/media"), policy)
    except TimeoutError:
        return {}


def _sample(directory, slug, now):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(slug + ".json", flags, dir_fd=directory)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > LIMIT:
            return None
        raw = os.read(fd, LIMIT + 1)
    finally:
        os.close(fd)
    if not raw or len(raw) != meta.st_size:
        return None
    obj = json.loads(raw)
    if not isinstance(obj, dict) or obj.get("connected") is not True:
        return None
    t, v = obj.get("t"), obj.get("v")
    if (
        obj.get("units", "F") != "F"
        or type(t) not in (float, int)
        or not now - 600 < t <= now
        or type(v) not in (float, int)
        or not 1 <= v <= 125
    ):
        return None
    return {"t": t, "v": v, "connected": True}


def read_rooms(root: Path, policy: object) -> dict:
    """No discovery, alternate paths or previous samples. Run in an executor."""
    if not isinstance(policy, dict):
        return {}
    folder, files = policy.get("folder"), policy.get("files")
    if (
        not isinstance(folder, str)
        or not SLUG.fullmatch(folder)
        or not isinstance(files, dict)
        or not 1 <= len(files) <= 32
    ):
        return {}
    try:
        directory = os.open(root / folder, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    except OSError:
        return {}
    result = {}
    try:
        now = time.time()
        for label, slug in files.items():
            if not (
                isinstance(label, str)
                and LABEL.fullmatch(label)
                and isinstance(slug, str)
                and SLUG.fullmatch(slug)
            ):
                continue
            try:
                if record := _sample(directory, slug, now):
                    result[label] = record
            except (OSError, ValueError, RecursionError):
                continue
    finally:
        os.close(directory)
    return result
