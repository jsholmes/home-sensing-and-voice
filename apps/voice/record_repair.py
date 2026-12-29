"""Record one checked release locally. Never runs a command, a model or a deployment."""

import argparse
import json
import os
import re
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from .review_turns import (
        digest,
        files,
        private_json,
        private_root,
        validate_receipt,
    )
else:
    from review_turns import digest, files, private_json, private_root, validate_receipt


def record(folder, case, hours, *, release, passed, note, state):
    root = private_root(folder)
    if not re.fullmatch("[0-9a-f]{16}", case):
        raise ValueError("Invalid case")
    (path,) = [p for p in files(root, hours=hours) if p.stem[-16:] == case]
    stamp = path.lstat().st_mtime_ns
    if time.time() - int(path.name[5:21]) / 1e6 < 120:
        raise ValueError("Wait for the review to finish")
    data = private_json(path)
    new = validate_receipt(
        {
            "case": case,
            "digest": digest(data),
            "state": state,
            "passed": passed,
            "release": release,
            "note": note,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        },
        data,
    )
    target = path.with_suffix(".repair.json")
    try:
        old = validate_receipt(private_json(target), data)
    except FileNotFoundError:
        old = None
    if old and {**old, "at": new["at"]} == new:
        return
    if state == "deployed":
        if old and old["state"] != "reopened":
            raise ValueError("Reopen before replacing an existing fix")
    elif (
        not old
        or old["release"] != release
        or state
        not in (
            ("verified", "reopened") if old["state"] == "deployed" else ("reopened",)
        )
    ):
        raise ValueError("Expected a matching deployment")
    with tempfile.NamedTemporaryFile(dir=root, prefix=".pending-", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(json.dumps(new, allow_nan=False).encode())
            out.flush()
            os.fsync(out.fileno())
            if path.lstat().st_mtime_ns != stamp or private_json(path) != data:
                raise ValueError("Evidence changed while writing")
            if old:
                if validate_receipt(private_json(target), data) != old:
                    raise ValueError("Receipt changed")
                os.replace(temp, target)
            else:
                os.link(temp, target)
        finally:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument(
        "--state", choices=("deployed", "verified", "reopened"), required=True
    )
    parser.add_argument("--release", required=True, help="Full tested Git commit")
    parser.add_argument("--passed", type=int, required=True)
    parser.add_argument(
        "--note", required=True, help="Brief operator summary without private details"
    )
    args = parser.parse_args()
    try:
        cfg = private_json(args.config)
        record(
            cfg["transcript_dir"],
            args.case,
            cfg.get("trace_hours", 24),
            release=args.release,
            passed=args.passed,
            note=args.note,
            state=args.state,
        )
    except (ValueError, TypeError, KeyError, RecursionError, OSError):
        parser.error(
            "Cannot record this change. Check retention, evidence, state and release."
        )
    print(f"Recorded {args.state} for {args.case} on {args.release[:8]}")


if __name__ == "__main__":
    main()
