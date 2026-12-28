"""Log adapter registry for GachaOrchestrator."""

from __future__ import annotations

from typing import Callable, Dict

from .generic import parse_generic_log
from .maa import parse_maa_log
from .march7th import parse_march7th_log
from .ok_script import parse_ok_script_log

ADAPTERS: Dict[str, Callable] = {
    "generic": parse_generic_log,
    "ok_script": parse_ok_script_log,
    "march7th": parse_march7th_log,
    "maa": parse_maa_log,
}


def analyze_task_log(adapter_name: str, task: dict, since_ts: float, offset: int = 0) -> dict:
    """Analyze the latest log file for a task using the configured adapter."""
    fn = ADAPTERS.get(adapter_name, parse_generic_log)
    return fn(task, since_ts, offset=offset)
