"""GachaOrchestrator: Log monitor + serial auto-rerun via original Windows Tasks + Discord Webhook."""

from __future__ import annotations

import argparse
import json
import msvcrt
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import psutil

from adapters import analyze_task_log
from adapters.generic import find_latest_log
from notifier.discord_webhook import send_discord_webhook

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
LOCK_FILE = BASE_DIR / ".orchestrator.lock"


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


def acquire_mutex():
    """Ensure only one auto-rerun orchestrator instance runs at a time."""
    fp = open(LOCK_FILE, "w")
    try:
        msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        return fp
    except OSError:
        fp.close()
        return None


def is_any_process_running(names: List[str]) -> bool:
    targets = {n.lower() for n in names}
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").lower() in targets:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def kill_processes(names: List[str]) -> None:
    for name in names:
        subprocess.run(
            ["taskkill", "/F", "/T", "/IM", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def inspect_task(task_id: str, task: dict, since_ts: float | None = None, offset: int = 0) -> dict:
    """Read-only inspection of today's log file for a configured tool."""
    name = task.get("display_name", task_id)
    if not task.get("enabled", True):
        return {"id": task_id, "name": name, "status": "SKIPPED", "attempts": 1, "duration_sec": 0, "errors": []}

    cutoff = since_ts if since_ts is not None else datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    adapter = task.get("adapter", "generic")
    log_info = analyze_task_log(adapter, task, cutoff, offset=offset)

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
        "sentinel_matched": bool(log_info.get("sentinel_matched")),
        "attempts": 1,
        "duration_sec": 0,
        "last_stage": log_info.get("last_stage"),
        "errors": log_info.get("errors", []),
        "log_file": log_info.get("log_file"),
        "screenshot": None,
    }


def rerun_via_windows_scheduler(task_id: str, task: dict) -> dict:
    """Clean leftover processes, record byte offset, trigger original Windows Task, and wait."""
    name = task.get("display_name", task_id)
    tn = (task.get("windows_task_name") or "").strip()
    if not tn:
        return {"id": task_id, "name": name, "status": "FAILED", "attempts": 1, "duration_sec": 0, "errors": ["未設定原 Windows 排程名稱，無法自動補跑"]}

    cleanup = task.get("cleanup_processes", [])
    watch = task.get("watch_processes", [])
    timeout_sec = int(task.get("rerun_timeout_sec", 1800))
    adapter = task.get("adapter", "generic")
    log_glob = task.get("log_glob", "")

    if cleanup:
        kill_processes(cleanup)
        time.sleep(5)

    # Record baseline log file & byte offset BEFORE triggering rerun
    pre_log = find_latest_log(log_glob, 0)
    baseline_log = str(pre_log) if pre_log else None
    start_offset = pre_log.stat().st_size if pre_log else 0

    start_ts = time.time()
    res = subprocess.run(["schtasks", "/Run", "/TN", tn], capture_output=True, text=True)
    if res.returncode != 0:
        return {
            "id": task_id,
            "name": name,
            "status": "FAILED",
            "attempts": 2,
            "duration_sec": 0,
            "errors": [f"呼叫原排程「{tn}」失敗: {(res.stderr or res.stdout).strip()}"],
        }

    time.sleep(15)
    deadline = start_ts + timeout_sec
    timed_out = True
    while time.time() < deadline:
        cur_log = find_latest_log(log_glob, start_ts)
        cur_offset = start_offset if (cur_log and str(cur_log) == baseline_log) else 0
        log_info = analyze_task_log(adapter, task, start_ts, offset=cur_offset)
        if log_info.get("sentinel_matched"):
            timed_out = False
            time.sleep(5)
            break
        if watch and not is_any_process_running(watch):
            timed_out = False
            break
        time.sleep(10)

    if cleanup:
        kill_processes(cleanup)

    cur_log = find_latest_log(log_glob, start_ts)
    cur_offset = start_offset if (cur_log and str(cur_log) == baseline_log) else 0
    final_info = analyze_task_log(adapter, task, start_ts, offset=cur_offset)
    elapsed = int(time.time() - start_ts)

    if timed_out:
        status = "TIMEOUT"
    elif final_info.get("errors"):
        status = "WARN_ERRORS"
    elif final_info.get("sentinel_matched"):
        status = "HEALED"
    else:
        status = "INCOMPLETE"

    return {
        "id": task_id,
        "name": name,
        "status": status,
        "attempts": 2,
        "duration_sec": elapsed,
        "last_stage": final_info.get("last_stage"),
        "errors": final_info.get("errors", []),
        "log_file": final_info.get("log_file"),
        "screenshot": None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="GachaOrchestrator - 日誌巡檢與失敗自動補跑")
    parser.add_argument("--config", default=str(BASE_DIR / "tasks.json"), help="設定檔路徑")
    parser.add_argument("--task", help="僅檢查單一項目 ID")
    parser.add_argument("--no-heal", action="store_true", help="只檢查日誌，不自動補跑失敗項目")
    parser.add_argument("--no-notify", action="store_true", help="不發送 Discord Webhook")
    args = parser.parse_args()

    load_env(BASE_DIR / ".env")

    cfg_path = Path(args.config)
    if not cfg_path.is_file():
        print(f"[Error] 找不到設定檔: {cfg_path}")
        return 1

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    tasks_map: Dict[str, dict] = cfg.get("tasks", {})
    auto_rerun = bool(cfg.get("auto_rerun_on_fail", True)) and not args.no_heal

    lock_fp = None
    if auto_rerun:
        lock_fp = acquire_mutex()
        if lock_fp is None:
            print("[Mutex] 已有另一個自動補跑實例正在執行中，本次退出。")
            return 2

    try:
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
        initial_results: List[dict] = [inspect_task(tid, tasks_map[tid]) for tid in ordered_ids]
        need_rerun = [
            tid
            for tid, res in zip(ordered_ids, initial_results)
            if auto_rerun and res["status"] in ("WARN_ERRORS", "INCOMPLETE", "MISSING_LOG") and tasks_map[tid].get("windows_task_name")
        ]

        webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        if need_rerun and not args.no_notify and webhook_url:
            pre_report = {
                "profile": f"{label} (初檢，準備補跑 {len(need_rerun)} 項)",
                "webhook_username": cfg.get("webhook_username", "二遊腳本監督員"),
                "started_at_short": started_dt.strftime("%H:%M"),
                "finished_at_short": datetime.now().strftime("%H:%M"),
                "total_duration_sec": 0,
                "ok_count": sum(1 for r in initial_results if r["status"] == "OK"),
                "results": initial_results,
            }
            send_discord_webhook(webhook_url, pre_report)

        results: List[dict] = []
        for tid, res in zip(ordered_ids, initial_results):
            if tid in need_rerun:
                t = tasks_map[tid]
                print(f"[{tid}] 偵測到狀態 {res['status']}，透過原排程「{t['windows_task_name']}」串行補跑 1 次...")
                res = rerun_via_windows_scheduler(tid, t)
            results.append(res)

        finished_dt = datetime.now()
        ok_count = sum(1 for r in results if r["status"] in ("OK", "HEALED"))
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
            if webhook_url:
                sent = send_discord_webhook(webhook_url, report)
                print(f"[Webhook] 發送結果: {'成功' if sent else '失敗'}")
            else:
                print("[Webhook] 未設定 DISCORD_WEBHOOK_URL，略過推播。")
    finally:
        if lock_fp is not None:
            try:
                msvcrt.locking(lock_fp.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            lock_fp.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
