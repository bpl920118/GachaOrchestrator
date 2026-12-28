"""Log adapter for March7th Assistant (Honkai: Star Rail)."""

from __future__ import annotations

import re

from .generic import filter_lines_since_date, find_latest_log, read_tail_lines

STAGE_RE = re.compile(r"(?:开始执行|正在运行|开始)[:：\s]*([^\r\n]+)")
DEFAULT_SUCCESS = ("所有任务已完成", "任务完成", "程序即将退出", "All tasks completed")
DEFAULT_ERRORS = ("ERROR", "CRITICAL", "Exception", "Traceback", "发生错误")


def parse_march7th_log(task: dict, since_ts: float, offset: int = 0) -> dict:
    """Parse March7th Assistant log for last stage and key failure lines."""
    log_path = find_latest_log(task.get("log_glob", ""), since_ts)
    if not log_path:
        return {"log_file": None, "sentinel_matched": False, "last_stage": None, "errors": [], "tail_lines": []}

    lines = read_tail_lines(log_path, offset=offset)
    if offset == 0:
        lines = filter_lines_since_date(lines, since_ts)
    success_kws = tuple(task.get("success_keywords", [])) or DEFAULT_SUCCESS
    error_kws = tuple(task.get("error_keywords", [])) or DEFAULT_ERRORS

    sentinel_matched = any(any(k in line for k in success_kws) for line in lines)

    last_stage = None
    for line in reversed(lines):
        m = STAGE_RE.search(line)
        if m:
            last_stage = m.group(1).strip()[:160]
            break

    errors = []
    for line in lines:
        if "| INFO |" in line or "| DEBUG |" in line or "| TRACE |" in line:
            continue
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
