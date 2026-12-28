"""Auto-updater for GachaOrchestrator (supports both git pull and zip overlay)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VERSION_FILE = BASE_DIR / "VERSION"
GITHUB_REPO = "bpl920118/GachaOrchestrator"
RAW_VERSION_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/VERSION"
MAIN_ZIP_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/main.zip"

PRESERVE_NAMES = {".env", "tasks.json", "reports", ".git", "__pycache__", ".orchestrator.lock"}


def get_local_version() -> str:
    if VERSION_FILE.is_file():
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    return "0.0.0"


def _parse_ver(v: str) -> tuple[int, ...]:
    parts = []
    for x in v.strip().lstrip("v").split("."):
        try:
            parts.append(int(x))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def check_remote_version(timeout: int = 5) -> str | None:
    """Fetch remote VERSION string from GitHub main branch."""
    req = urllib.request.Request(RAW_VERSION_URL, headers={"User-Agent": "GachaOrchestrator-Updater/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8").strip()
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def has_update() -> tuple[bool, str, str | None]:
    """Return (update_available, local_ver, remote_ver)."""
    local_v = get_local_version()
    remote_v = check_remote_version()
    if not remote_v:
        return False, local_v, None
    return _parse_ver(remote_v) > _parse_ver(local_v), local_v, remote_v


def apply_update() -> tuple[bool, str]:
    """Update code from GitHub while preserving .env, tasks.json, and reports/."""
    if (BASE_DIR / ".git").is_dir():
        res = subprocess.run(
            ["git", "pull", "--ff-only", "origin", "main"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
        )
        if res.returncode == 0:
            return True, f"已透過 Git 更新至最新版本 ({get_local_version()})。"
        return False, f"Git 更新失敗: {res.stderr or res.stdout}"

    # Fallback for friends who downloaded the ZIP archive without Git
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            zip_path = tmp_dir / "main.zip"
            req = urllib.request.Request(MAIN_ZIP_URL, headers={"User-Agent": "GachaOrchestrator-Updater/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                zip_path.write_bytes(resp.read())

            extract_dir = tmp_dir / "extracted"
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            roots = [d for d in extract_dir.iterdir() if d.is_dir()]
            if not roots:
                return False, "下載的更新壓縮檔為空。"
            src_root = roots[0]

            for item in src_root.iterdir():
                if item.name in PRESERVE_NAMES:
                    continue
                dest = BASE_DIR / item.name
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dest)

        return True, f"已成功下載並套用最新版本 ({get_local_version()})，個人設定已完整保留。"
    except Exception as exc:
        return False, f"下載更新失敗: {exc}"
