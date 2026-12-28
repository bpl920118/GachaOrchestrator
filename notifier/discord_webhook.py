"""One-way Discord Webhook notifier with Embed summary and failure screenshots."""

from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import List

STATUS_ICON = {
    "OK": "✅",
    "HEALED": "🔄",
    "WARN_ERRORS": "⚠️",
    "INCOMPLETE": "⚠️",
    "MISSING_LOG": "❓",
    "TIMEOUT": "❌",
    "FAILED": "❌",
    "DRY_RUN": "🧪",
    "SKIPPED": "⏭️",
}


def _format_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    mins, secs = divmod(seconds, 60)
    if mins < 60:
        return f"{mins}m {secs}s" if secs else f"{mins}m"
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins}m"


def build_discord_payload(report: dict) -> tuple[dict, List[Path]]:
    """Build Discord Webhook JSON payload and list of screenshot files to attach."""
    results = report.get("results", [])
    has_failure = any(r["status"] in ("TIMEOUT", "FAILED") for r in results)
    has_warn = any(r["status"] in ("WARN_ERRORS", "HEALED", "INCOMPLETE", "MISSING_LOG") for r in results)

    color = 0xE74C3C if has_failure else (0xF39C12 if has_warn else 0x2ECC71)
    title = (
        f"📋 二遊自動化戰報｜{report.get('profile', 'custom')} "
        f"({report.get('started_at_short', '')} ～ {report.get('finished_at_short', '')})"
    )

    lines: List[str] = []
    attachments: List[Path] = []

    for r in results:
        icon = STATUS_ICON.get(r["status"], "❔")
        dur = _format_duration(r.get("duration_sec", 0))
        retry_note = f"｜重試 {r['attempts'] - 1} 次" if r.get("attempts", 1) > 1 else ""
        line = f"{icon} **{r['name']}**｜`{dur}`{retry_note}｜`{r['status']}`"
        lines.append(line)

        if r.get("last_stage") and r["status"] != "OK":
            lines.append(f"└ 最後階段：`{r['last_stage']}`")
        if r.get("errors"):
            for err in r["errors"][-2:]:
                lines.append(f"└ `{err[:140]}`")

        shot = r.get("screenshot")
        if shot and Path(shot).is_file() and len(attachments) < 4:
            attachments.append(Path(shot))

    description = "\n".join(lines) if lines else "沒有可執行的任務。"
    if len(description) > 3900:
        description = description[:3900] + "\n...(略)"

    payload = {
        "username": report.get("webhook_username", "二遊腳本監督員"),
        "embeds": [
            {
                "title": title,
                "description": description,
                "color": color,
                "footer": {
                    "text": f"總耗時 {_format_duration(report.get('total_duration_sec', 0))}｜成功 {report.get('ok_count', 0)}/{len(results)}"
                },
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
                "User-Agent": "GachaOrchestrator/1.0",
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
                "User-Agent": "GachaOrchestrator/1.0",
            },
            method="POST",
        )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return 200 <= resp.status < 300
    except urllib.error.URLError as exc:
        print(f"[Webhook] 發送失敗: {exc}")
        return False
