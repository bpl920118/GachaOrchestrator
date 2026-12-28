"""Log adapter for MAA and MaaEnd."""

from __future__ import annotations

from .generic import filter_lines_since_date, find_latest_log, read_tail_lines

DEFAULT_SUCCESS = (
    "全部任务已完成",
    "已完成全部任务",
    "All tasks completed",
    "Task finished",
    "tasks-completed",
    "CheckAfterCompleted",
    "MaaAssistantArknights GUI exited",
)
DEFAULT_ERRORS = ("ERROR", "[ERR]", "CRITICAL", "Exception", "Traceback", "任务失败", "执行失败")


def parse_maa_log(task: dict, since_ts: float, offset: int = 0) -> dict:
    """Parse MAA / MaaEnd log for completion sentinel and recent errors."""
    log_path = find_latest_log(task.get("log_glob", ""), since_ts)
    if not log_path:
        return {"log_file": None, "sentinel_matched": False, "last_stage": None, "errors": [], "tail_lines": []}

    lines = read_tail_lines(log_path, offset=offset)
    if offset == 0:
        lines = filter_lines_since_date(lines, since_ts)
    success_kws = tuple(task.get("success_keywords", [])) or DEFAULT_SUCCESS
    error_kws = tuple(task.get("error_keywords", [])) or DEFAULT_ERRORS

    sentinel_matched = any(any(k in line for k in success_kws) for line in lines)

    errors = []
    for line in lines:
        if " INFO " in line or "[INF]" in line or "[TRC]" in line or " DEBUG " in line or " TRACE " in line:
            continue
        if sentinel_matched and "連線失敗" in line:
            continue
        if any(k in line for k in error_kws):
            cleaned = line.strip()[:200]
            if cleaned and cleaned not in errors:
                errors.append(cleaned)

    return {
        "log_file": str(log_path),
        "sentinel_matched": sentinel_matched,
        "last_stage": None,
        "errors": errors[-5:],
        "tail_lines": [l.strip() for l in lines[-40:] if l.strip()],
    }
