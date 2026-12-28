"""GachaOrchestrator: Pure, lightweight log monitor & Discord Webhook reporter."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from adapters import analyze_task_log
from notifier.discord_webhook import send_discord_webhook

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"


def load_env(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from .env without external dependencies."""
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def inspect_task(task_id: str, task: dict) -> dict:
    """Read-only inspection of today's log file for a configured tool."""
    name = task.get("display_name", task_id)
    if not task.get("enabled", True):
        return {"id": task_id, "name": name, "status": "SKIPPED", "attempts": 1, "duration_sec": 0, "errors": []}

    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    adapter = task.get("adapter", "generic")
    log_info = analyze_task_log(adapter, task, today_start)

    if not log_info.get("log_file"):
        status = "MISSING_LOG"
    elif log_info.get("errors"):
        status = "WARN_ERRORS"
    elif log_info.get("sentinel_matched"):
        status = "OK"
    else:
        status = "INCOMPLETE"

    return {
        "id": task_id,
        "name": name,
        "status": status,
        "attempts": 1,
        "duration_sec": 0,
        "last_stage": log_info.get("last_stage"),
        "errors": log_info.get("errors", []),
        "log_file": log_info.get("log_file"),
        "screenshot": None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="GachaOrchestrator - 純日誌巡檢與 Discord 通知")
    parser.add_argument("--config", default=str(BASE_DIR / "tasks.json"), help="設定檔路徑 (預設 tasks.json)")
    parser.add_argument("--task", help="僅巡檢單一項目 ID")
    parser.add_argument("--no-notify", action="store_true", help="不發送 Discord Webhook")
    args = parser.parse_args()

    load_env(BASE_DIR / ".env")

    cfg_path = Path(args.config)
    if not cfg_path.is_file():
        print(f"[Error] 找不到設定檔: {cfg_path}")
        return 1

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    tasks_map: Dict[str, dict] = cfg.get("tasks", {})

    if args.task:
        if args.task not in tasks_map:
            print(f"[Error] 找不到監控項目: {args.task}")
            return 1
        ordered_ids = [args.task]
        label = f"task:{args.task}"
    else:
        ordered_ids = [
            tid for tid, _ in sorted(tasks_map.items(), key=lambda kv: kv[1].get("schedule_time", "99:99"))
        ]
        label = "daily-inspect"

    started_dt = datetime.now()
    results: List[dict] = [inspect_task(tid, tasks_map[tid]) for tid in ordered_ids]
    finished_dt = datetime.now()

    ok_count = sum(1 for r in results if r["status"] == "OK")
    report = {
        "profile": label,
        "webhook_username": cfg.get("webhook_username", "二遊腳本監督員"),
        "started_at": started_dt.isoformat(timespec="seconds"),
        "finished_at": finished_dt.isoformat(timespec="seconds"),
        "started_at_short": started_dt.strftime("%H:%M"),
        "finished_at_short": finished_dt.strftime("%H:%M"),
        "total_duration_sec": int((finished_dt - started_dt).total_seconds()),
        "ok_count": ok_count,
        "results": results,
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / "daily_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if not args.no_notify:
        webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        if webhook_url:
            sent = send_discord_webhook(webhook_url, report)
            print(f"[Webhook] 發送結果: {'成功' if sent else '失敗'}")
        else:
            print("[Webhook] 未設定 DISCORD_WEBHOOK_URL，略過推播。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
