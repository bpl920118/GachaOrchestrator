"""One-way Discord Webhook notifier with concise, human-readable Chinese summaries."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import List

# Map noisy technical errors into short plain-language reasons (None = ignore noise)
ERROR_TRANSLATIONS: list[tuple[str, str | None]] = [
    ("Failed to set startup", None),
    ("请关闭帧率监控HUD", None),
    ("工具箱-游戏截图", None),
    ("当前界面：未知", None),
    ("无法识别当前游戏界面", "無法識別遊戲畫面（可能被遮擋或畫面異常）"),
    ("try_capture_a_frame", "無法擷取遊戲畫面（視窗可能被關閉或最小化）"),
    ("CombatCheck:target_enemy failed", "戰鬥索敵曾重試"),
    ("連線失敗", "遊戲連線失敗"),
    ("可用幹員不足", "基建可用幹員不足"),
    ("保存运行历史失败", "寫入歷史紀錄權限不足"),
    ("更新", "遇到遊戲更新中斷"),
]


def _humanize_stage(stage: str | None) -> str | None:
    if not stage:
        return None
    cleaned = re.sub(r"[-=_]{3,}", "", stage).strip()
    return cleaned or None


def _humanize_errors(raw_errors: list[str]) -> list[str]:
    reasons: list[str] = []
    for err in raw_errors:
        matched = False
        for key, label in ERROR_TRANSLATIONS:
            if key in err:
                matched = True
                if label and label not in reasons:
                    reasons.append(label)
                break
        if not matched:
            # Strip leading timestamp/logger prefix for readability
            short = re.sub(r"^\[?\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}[^\]]*\]?\s*\|?\s*(ERROR|ERR|WARN)?\s*\|?\s*", "", err).strip()
            short = short[:80]
            if short and short not in reasons:
                reasons.append(short)
    return reasons[:2]


def build_discord_payload(report: dict) -> tuple[dict, List[Path]]:
    """Build clean, human-readable Discord Webhook Embed payload."""
    results = report.get("results", [])
    now_str = datetime.now().strftime("%m/%d %H:%M")

    lines: List[str] = []
    attachments: List[Path] = []
    ok_total = 0
    has_fail = False
    has_warn = False

    for r in results:
        status = r["status"]
        name = r["name"]
        stage = _humanize_stage(r.get("last_stage"))
        reasons = _humanize_errors(r.get("errors", []))
        sentinel = r.get("sentinel_matched", False)

        if status == "SKIPPED":
            continue

        if status == "OK" or (status == "WARN_ERRORS" and not reasons):
            ok_total += 1
            lines.append(f"✅ **{name}** — 已完成")
        elif status == "WARN_ERRORS" and sentinel:
            ok_total += 1
            note = f"（{reasons[0]}，已正常結束）" if reasons else "（過程有小重試，已正常結束）"
            lines.append(f"✅ **{name}** — 已完成 {note}")
        elif status == "HEALED":
            ok_total += 1
            lines.append(f"🔄 **{name}** — 自動補跑完成")
        elif status in ("WARN_ERRORS", "FAILED", "TIMEOUT"):
            has_fail = True
            detail = "；".join(reasons) if reasons else "執行發生錯誤"
            if stage:
                lines.append(f"❌ **{name}** — 卡在「{stage}」：{detail}")
            else:
                lines.append(f"❌ **{name}** — {detail}")
        elif status == "INCOMPLETE":
            has_warn = True
            lines.append(f"⚠️ **{name}** — 未完成（可能中途被關閉）")
        elif status == "MISSING_LOG":
            has_warn = True
            lines.append(f"❓ **{name}** — 今日尚未執行")

        shot = r.get("screenshot")
        if shot and Path(shot).is_file() and len(attachments) < 4:
            attachments.append(Path(shot))

    color = 0xE74C3C if has_fail else (0xF39C12 if has_warn else 0x2ECC71)
    active_count = sum(1 for r in results if r["status"] != "SKIPPED")
    title = f"📋 每日腳本檢查報告（{now_str}）"
    description = "\n".join(lines) if lines else "沒有啟用的監控項目。"

    payload = {
        "username": report.get("webhook_username", "二遊腳本監督員"),
        "embeds": [
            {
                "title": title,
                "description": description,
                "color": color,
                "footer": {"text": f"正常完成 {ok_total}/{active_count}"},
            }
        ],
    }
    return payload, attachments


def send_discord_webhook(webhook_url: str, report: dict) -> bool:
    """Send report + optional screenshot files to a Discord Webhook using stdlib."""
    if not webhook_url:
        return False

    payload, attachments = build_discord_payload(report)

    if not attachments:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            webhook_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "GachaOrchestrator/2.2",
            },
            method="POST",
        )
    else:
        boundary = uuid.uuid4().hex
        body_parts: List[bytes] = []

        body_parts.append(f"--{boundary}\r\n".encode("utf-8"))
        body_parts.append(b'Content-Disposition: form-data; name="payload_json"\r\n')
        body_parts.append(b"Content-Type: application/json\r\n\r\n")
        body_parts.append(json.dumps(payload).encode("utf-8"))
        body_parts.append(b"\r\n")

        for idx, file_path in enumerate(attachments):
            mime = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
            body_parts.append(f"--{boundary}\r\n".encode("utf-8"))
            body_parts.append(
                f'Content-Disposition: form-data; name="files[{idx}]"; filename="{os.path.basename(file_path)}"\r\n'.encode("utf-8")
            )
            body_parts.append(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
            body_parts.append(file_path.read_bytes())
            body_parts.append(b"\r\n")

        body_parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        data = b"".join(body_parts)
        req = urllib.request.Request(
            webhook_url,
            data=data,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "GachaOrchestrator/2.2",
            },
            method="POST",
        )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return 200 <= resp.status < 300
    except urllib.error.URLError as exc:
        print(f"[Webhook] 發送失敗: {exc}")
        return False
