"""Generic log adapter: works with any script via configurable keywords and byte-offset slicing."""

from __future__ import annotations

import glob
import os
import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional

DATE_PREFIX_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def filter_lines_since_date(lines: List[str], since_ts: float) -> List[str]:
    """If lines carry YYYY-MM-DD timestamps, drop lines from earlier dates."""
    if since_ts <= 0:
        return lines
    min_date = datetime.fromtimestamp(since_ts).strftime("%Y-%m-%d")
    filtered: List[str] = []
    keep = True
    for line in lines:
        m = DATE_PREFIX_RE.search(line[:32])
        if m:
            keep = m.group(1) >= min_date
        if keep:
            filtered.append(line)
    return filtered


def find_latest_log(log_glob: str, since_ts: float) -> Optional[Path]:
    """Return the newest log file matching log_glob modified at or after since_ts."""
    if not log_glob:
        return None
    matches = [Path(p) for p in glob.glob(log_glob) if os.path.isfile(p)]
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    newest = matches[0]
    if newest.stat().st_mtime < since_ts - 5:
        return None
    return newest


def read_tail_lines(path: Path, max_bytes: int = 262144, offset: int = 0) -> List[str]:
    """Read lines from a log file, starting at byte offset if valid (or last max_bytes)."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        if offset > 0:
            if size >= offset:
                f.seek(offset)
            # If file rotated (size < offset), read from 0
        elif size > max_bytes:
            f.seek(size - max_bytes)
        raw = f.read()

    for enc in ("utf-8", "gb18030", "cp950"):
        try:
            return raw.decode(enc).splitlines()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore").splitlines()


def parse_generic_log(task: dict, since_ts: float, offset: int = 0) -> dict:
    """Extract success sentinel, last stage, and recent error lines."""
    log_path = find_latest_log(task.get("log_glob", ""), since_ts)
    if not log_path:
        return {
            "log_file": None,
            "sentinel_matched": False,
            "last_stage": None,
            "errors": [],
            "tail_lines": [],
        }

    lines = read_tail_lines(log_path, offset=offset)
    success_kws = task.get("success_keywords", [])
    error_kws = task.get("error_keywords", ["ERROR", "CRITICAL", "Exception", "Traceback"])
    stage_kws = task.get("stage_keywords", [])

    sentinel_matched = any(any(k in line for k in success_kws) for line in lines) if success_kws else False

    last_stage = None
    if stage_kws:
        for line in reversed(lines):
            if any(k in line for k in stage_kws):
                last_stage = line.strip()[:160]
                break

    errors = []
    for line in lines:
        if any(k in line for k in error_kws):
            cleaned = line.strip()[:200]
            if cleaned and cleaned not in errors:
                errors.append(cleaned)

    return {
        "log_file": str(log_path),
        "sentinel_matched": sentinel_matched,
        "last_stage": last_stage,
        "errors": errors[-5:],
        "tail_lines": [l.strip() for l in lines[-40:] if l.strip()],
    }
