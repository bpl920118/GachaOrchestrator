"""Log adapter for ok-script family (ok-nte, ok-ww, yes-bd2, ok-sp)."""

from __future__ import annotations

import re

from .generic import find_latest_log, read_tail_lines

STAGE_RE = re.compile(r"(?:开始执行|Start task|Running task|当前阶段|开始)[:：\s]+(.+)", re.IGNORECASE)
DEFAULT_SUCCESS = ("任务全部完成", "All tasks completed", "DailyRoutineTask finished", "DailyTask finished", "退出程序")
DEFAULT_ERRORS = ("ERROR", "CRITICAL", "Exception", "Traceback", "失败", "中断")


def parse_ok_script_log(task: dict, since_ts: float, offset: int = 0) -> dict:
    """Parse ok-script log for completion sentinel, current stage, and errors."""
    log_path = find_latest_log(task.get("log_glob", ""), since_ts)
    if not log_path:
        return {"log_file": None, "sentinel_matched": False, "last_stage": None, "errors": [], "tail_lines": []}

    lines = read_tail_lines(log_path, offset=offset)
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
        if " INFO " in line or " INFO [" in line or "DEBUG" in line:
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
