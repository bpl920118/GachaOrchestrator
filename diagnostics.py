"""Diagnostic bundle exporter for easy troubleshooting and sharing."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime
from pathlib import Path

from adapters.generic import find_latest_log, read_tail_lines

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
SCREENSHOTS_DIR = REPORTS_DIR / "screenshots"
TASKS_PATH = BASE_DIR / "tasks.json"


def export_diagnostic_bundle(out_dir: Path | None = None) -> Path:
    """Create a safe .zip containing report JSON, screenshots, tasks.json (no .env!), and log tails."""
    target_dir = out_dir or REPORTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = target_dir / f"debug_bundle_{ts}.zip"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if TASKS_PATH.is_file():
            zf.write(TASKS_PATH, arcname="tasks.json")

        report_json = REPORTS_DIR / "daily_report.json"
        if report_json.is_file():
            zf.write(report_json, arcname="daily_report.json")

        if SCREENSHOTS_DIR.is_dir():
            shots = sorted(SCREENSHOTS_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]
            for s in shots:
                zf.write(s, arcname=f"screenshots/{s.name}")

        if TASKS_PATH.is_file():
            try:
                cfg = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
                for tid, t in cfg.get("tasks", {}).items():
                    log_glob = t.get("log_glob", "")
                    log_file = find_latest_log(log_glob, 0)
                    if log_file and log_file.is_file():
                        tail = read_tail_lines(log_file, max_bytes=131072)[-300:]
                        zf.writestr(f"logs/{tid}_{log_file.name}", "\n".join(tail))
            except Exception as exc:
                zf.writestr("logs/export_error.txt", str(exc))

    return zip_path
