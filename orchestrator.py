"""GachaOrchestrator: Modular, serial Windows runner with auto-heal, screenshots, and Discord Webhook reporting."""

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
from typing import Dict, List, Optional

import psutil

from adapters import analyze_task_log
from notifier.discord_webhook import send_discord_webhook

BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
SCREENSHOTS_DIR = REPORTS_DIR / "screenshots"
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
    """Ensure only one orchestrator instance runs at a time on Windows."""
    fp = open(LOCK_FILE, "w")
    try:
        msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        return fp
    except OSError:
        fp.close()
        return None


def is_process_running(names: List[str]) -> bool:
    """Check if any process matching the given exe names is currently alive."""
    targets = {n.lower() for n in names}
    for proc in psutil.process_iter(["name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if pname in targets:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def kill_processes(names: List[str]) -> None:
    """Force-kill leftover script and game processes cleanly."""
    for name in names:
        subprocess.run(
            ["taskkill", "/F", "/T", "/IM", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def capture_screenshot(task_id: str) -> Optional[str]:
    """Capture current desktop before killing processes on failure/timeout."""
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = SCREENSHOTS_DIR / f"{task_id}_{ts}.png"
    try:
        from PIL import ImageGrab

        try:
            img = ImageGrab.grab(all_screens=True)
        except Exception:
            img = ImageGrab.grab()
        img.save(out_path)
        return str(out_path)
    except Exception as exc:
        print(f"[Screenshot] PIL 截圖失敗: {exc}")
        return None


def wait_for_task(proc: subprocess.Popen, task: dict, start_ts: float) -> tuple[str, Optional[int]]:
    """Monitor process lifecycle according to wait_mode: process_exit | watch_process | log_sentinel."""
    mode = task.get("wait_mode", "process_exit")
    timeout_sec = int(task.get("timeout_sec", 1800))
    deadline = start_ts + timeout_sec
    watch_names = task.get("watch_processes", [])
    adapter = task.get("adapter", "generic")

    if mode == "process_exit":
        try:
            rc = proc.wait(timeout=timeout_sec)
            return ("EXITED", rc)
        except subprocess.TimeoutExpired:
            return ("TIMEOUT", None)

    # Give detached launchers a brief grace period to spawn child workers
    time.sleep(5)
    while time.time() < deadline:
        if mode == "log_sentinel":
            log_info = analyze_task_log(adapter, task, start_ts)
            if log_info.get("sentinel_matched"):
                time.sleep(5)
                return ("SENTINEL_DONE", 0)

        if watch_names:
            if not is_process_running(watch_names) and proc.poll() is not None:
                return ("EXITED", proc.returncode)
        else:
            if proc.poll() is not None:
                return ("EXITED", proc.returncode)

        time.sleep(5)

    return ("TIMEOUT", None)


def should_retry(task: dict, wait_status: str, exit_code: Optional[int], elapsed: float, log_info: dict) -> bool:
    """Decide whether a failed/early-exit run qualifies for auto-heal retry."""
    if wait_status == "TIMEOUT":
        return True
    if exit_code not in (None, 0):
        return True

    min_valid = int(task.get("min_valid_sec", 0))
    if min_valid > 0 and elapsed < min_valid and not log_info.get("sentinel_matched"):
        return True

    retry_kws = task.get("retry_on_keywords", [])
    if retry_kws and log_info.get("errors"):
        joined = "\n".join(log_info["errors"])
        if any(k in joined for k in retry_kws):
            return True

    if log_info.get("errors") and not log_info.get("sentinel_matched") and task.get("retry_on_errors", False):
        return True

    return False


def run_single_task(task_id: str, task: dict, dry_run: bool = False) -> dict:
    """Execute a single task with timeout, auto-heal retry, screenshot on failure, and process cleanup."""
    name = task.get("display_name", task_id)
    if not task.get("enabled", True):
        return {"id": task_id, "name": name, "status": "SKIPPED", "attempts": 0, "duration_sec": 0, "errors": []}

    cmd = task.get("cmd", [])
    cwd = task.get("cwd") or None
    exe_path = Path(cmd[0]) if cmd else None

    if dry_run:
        exe_ok = exe_path.exists() if exe_path else False
        cwd_ok = Path(cwd).exists() if cwd else True
        errs = []
        if not exe_ok:
            errs.append(f"找不到執行檔: {exe_path}")
        if not cwd_ok:
            errs.append(f"找不到工作目錄: {cwd}")
        return {
            "id": task_id,
            "name": name,
            "status": "DRY_RUN" if (exe_ok and cwd_ok) else "FAILED",
            "attempts": 1,
            "duration_sec": 0,
            "last_stage": f"exe={exe_ok}, cwd={cwd_ok}",
            "errors": errs,
        }

    max_attempts = 1 + int(task.get("max_retries", 0))
    retry_delay = int(task.get("retry_delay_sec", 20))
    cleanup_names = task.get("cleanup_processes", [])
    adapter = task.get("adapter", "generic")

    overall_start = time.time()
    last_screenshot: Optional[str] = None
    last_log_info: dict = {}
    final_status = "FAILED"

    for attempt in range(1, max_attempts + 1):
        attempt_start = time.time()
        print(f"[{task_id}] 第 {attempt}/{max_attempts} 次啟動: {name}")

        try:
            proc = subprocess.Popen(cmd, cwd=cwd)
        except Exception as exc:
            last_log_info = {"last_stage": "啟動失敗", "errors": [str(exc)]}
            final_status = "FAILED"
            break

        wait_status, exit_code = wait_for_task(proc, task, attempt_start)
        elapsed = time.time() - attempt_start
        last_log_info = analyze_task_log(adapter, task, attempt_start)

        is_timeout = wait_status == "TIMEOUT"
        has_errors = bool(last_log_info.get("errors"))
        bad_exit = exit_code not in (None, 0)
        too_short = int(task.get("min_valid_sec", 0)) > 0 and elapsed < int(task.get("min_valid_sec", 0)) and not last_log_info.get("sentinel_matched")

        need_retry = attempt < max_attempts and should_retry(task, wait_status, exit_code, elapsed, last_log_info)

        if is_timeout or bad_exit or has_errors or too_short:
            if not need_retry:
                last_screenshot = capture_screenshot(task_id)

        if proc.poll() is None:
            proc.kill()
        if cleanup_names:
            kill_processes(cleanup_names)

        if not (is_timeout or bad_exit or too_short):
            if has_errors:
                final_status = "WARN_ERRORS"
            else:
                final_status = "HEALED" if attempt > 1 else "OK"
            break

        if need_retry:
            print(f"[{task_id}] 偵測到異常/熱更中斷 ({wait_status}, rc={exit_code}, {int(elapsed)}s)，等待 {retry_delay}s 後重試...")
            time.sleep(retry_delay)
            continue

        final_status = "TIMEOUT" if is_timeout else "FAILED"
        break

    return {
        "id": task_id,
        "name": name,
        "status": final_status,
        "attempts": attempt if "attempt" in locals() else 1,
        "duration_sec": int(time.time() - overall_start),
        "last_stage": last_log_info.get("last_stage"),
        "errors": last_log_info.get("errors", []),
        "log_file": last_log_info.get("log_file"),
        "screenshot": last_screenshot,
    }


def inspect_single_task(task_id: str, task: dict) -> dict:
    """Read-only inspection of today's log without launching or killing any process."""
    name = task.get("display_name", task_id)
    if not task.get("enabled", True):
        return {"id": task_id, "name": name, "status": "SKIPPED", "attempts": 0, "duration_sec": 0, "errors": []}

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


def rerun_via_scheduler(task_id: str, task: dict) -> tuple[bool, str]:
    """Trigger the tool's own Windows Scheduled Task (inherits its original UAC/Admin setup)."""
    tn = (task.get("windows_task_name") or "").strip()
    if tn:
        res = subprocess.run(["schtasks", "/Run", "/TN", tn], capture_output=True, text=True)
        if res.returncode == 0:
            return True, f"已透過原 Windows 排程「{tn}」觸發重跑。"
        return False, f"觸發排程「{tn}」失敗: {res.stderr or res.stdout}"

    cmd = task.get("cmd", [])
    if not cmd:
        return False, f"任務 {task_id} 沒有設定原排程名稱或執行檔。"
    subprocess.Popen(cmd, cwd=task.get("cwd") or None)
    return True, f"已直接啟動 {cmd[0]}。"


def main() -> int:
    parser = argparse.ArgumentParser(description="GachaOrchestrator - 模組化二遊串行/巡檢調度器")
    parser.add_argument("--config", default=str(BASE_DIR / "tasks.json"), help="設定檔路徑 (預設 tasks.json)")
    parser.add_argument("--profile", help="執行設定檔中的指定 profile (例如 morning / afternoon)")
    parser.add_argument("--task", help="僅執行單一任務 ID")
    parser.add_argument("--inspect", action="store_true", help="純日誌巡檢模式：只掃今日最新 Log 並發戰報，不啟動遊戲")
    parser.add_argument("--rerun", help="透過原 Windows 排程重跑指定任務 ID")
    parser.add_argument("--dry-run", action="store_true", help="僅檢查各任務路徑與設定，不實際啟動遊戲")
    parser.add_argument("--no-notify", action="store_true", help="不發送 Discord Webhook")
    args = parser.parse_args()

    load_env(BASE_DIR / ".env")

    cfg_path = Path(args.config)
    if not cfg_path.is_file():
        print(f"[Error] 找不到設定檔: {cfg_path}")
        return 1

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    tasks_map: Dict[str, dict] = cfg.get("tasks", {})
    profiles: Dict[str, List[str]] = cfg.get("profiles", {})

    if args.rerun:
        if args.rerun not in tasks_map:
            print(f"[Error] 找不到任務: {args.rerun}")
            return 1
        ok, msg = rerun_via_scheduler(args.rerun, tasks_map[args.rerun])
        print(msg)
        return 0 if ok else 1

    if args.task:
        queue = [args.task]
        profile_name = f"task:{args.task}"
    elif args.profile:
        if args.profile not in profiles:
            print(f"[Error] 找不到 profile: {args.profile}")
            return 1
        queue = profiles[args.profile]
        profile_name = args.profile
    else:
        default_profile = next(iter(profiles.keys()), None)
        if not default_profile:
            print("[Error] 設定檔中沒有任何 profile")
            return 1
        queue = profiles[default_profile]
        profile_name = default_profile

    lock_fp = None
    if not args.dry_run and not args.inspect:
        lock_fp = acquire_mutex()
        if lock_fp is None:
            print("[Mutex] 已有另一個 GachaOrchestrator 實例正在執行中，本次退出以避免視窗衝突。")
            return 2

    started_dt = datetime.now()
    results = []
    try:
        for tid in queue:
            if tid not in tasks_map:
                results.append({"id": tid, "name": tid, "status": "FAILED", "attempts": 0, "duration_sec": 0, "errors": [f"tasks.json 未定義任務: {tid}"]})
                continue
            if args.inspect:
                res = inspect_single_task(tid, tasks_map[tid])
            else:
                res = run_single_task(tid, tasks_map[tid], dry_run=args.dry_run)
            results.append(res)
    finally:
        if lock_fp is not None:
            try:
                msvcrt.locking(lock_fp.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            lock_fp.close()

    finished_dt = datetime.now()
    ok_count = sum(1 for r in results if r["status"] in ("OK", "HEALED", "DRY_RUN"))
    report = {
        "profile": profile_name,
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

    if not args.dry_run and not args.no_notify:
        webhook_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        if webhook_url:
            sent = send_discord_webhook(webhook_url, report)
            print(f"[Webhook] 發送結果: {'成功' if sent else '失敗'}")
        else:
            print("[Webhook] 未設定 DISCORD_WEBHOOK_URL，略過推播。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
