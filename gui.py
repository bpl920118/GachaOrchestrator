"""GachaOrchestrator Win11 Fluent Design GUI (Pure Log Monitor & Notifier)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    FluentIcon as FIF,
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    NavigationItemPosition,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TableWidget,
    Theme,
    setTheme,
)

from diagnostics import export_diagnostic_bundle
from notifier.discord_webhook import send_discord_webhook
from orchestrator import BASE_DIR, REPORTS_DIR, load_env
from updater import apply_update, get_local_version, has_update

TASKS_PATH = BASE_DIR / "tasks.json"
EXAMPLE_PATH = BASE_DIR / "tasks.example.json"
ENV_PATH = BASE_DIR / ".env"


def ensure_local_files() -> None:
    if not TASKS_PATH.is_file() and EXAMPLE_PATH.is_file():
        TASKS_PATH.write_text(EXAMPLE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    if not ENV_PATH.is_file():
        ENV_PATH.write_text("DISCORD_WEBHOOK_URL=\n", encoding="utf-8")


def detect_monitor_template(folder: Path) -> tuple[str, dict]:
    """Auto-detect a gacha script's log path, adapter, and cleanup processes from its folder."""
    name_low = folder.name.lower()

    if (folder / "userdata" / "logs").is_dir() or "march7th" in name_low:
        return "march7th", {
            "enabled": True,
            "schedule_time": "04:05",
            "display_name": "March7th",
            "adapter": "march7th",
            "log_glob": str(folder / "userdata" / "logs" / "20*.log"),
            "windows_task_name": "March7thAssistantAutostart",
            "watch_processes": ["March7th Assistant.exe", "m7a.exe", "StarRail.exe"],
            "cleanup_processes": ["StarRail.exe", "March7th Assistant.exe", "m7a.exe"],
            "rerun_timeout_sec": 1800,
        }

    if (folder / "debug" / "gui.log").is_file() or (folder / "debug" / "asst.log").is_file() or name_low == "maa":
        return "maa", {
            "enabled": True,
            "schedule_time": "04:00",
            "display_name": "MAA",
            "adapter": "maa",
            "log_glob": str(folder / "debug" / "gui.log"),
            "windows_task_name": "",
            "watch_processes": ["MAA.exe"],
            "cleanup_processes": ["MAA.exe"],
            "rerun_timeout_sec": 1800,
        }

    if "maaend" in name_low:
        return "maa_end", {
            "enabled": True,
            "schedule_time": "06:35",
            "display_name": "MaaEnd",
            "adapter": "maa",
            "log_glob": str(folder / "debug" / "*.log"),
            "windows_task_name": "MXU-MaaEnd",
            "watch_processes": ["MaaEnd.exe", "Endfield.exe"],
            "cleanup_processes": ["MaaEnd.exe", "Endfield.exe"],
            "rerun_timeout_sec": 1800,
        }

    if "yes-bd2" in name_low:
        return "yes_bd2", {
            "enabled": True,
            "schedule_time": "08:00",
            "display_name": "yes-bd2",
            "adapter": "ok_script",
            "log_glob": str(folder / "data" / "apps" / "yes-bd2" / "working" / "logs" / "ok-script*.log"),
            "windows_task_name": "",
            "watch_processes": ["pythonw.exe", "BrownDust II.exe"],
            "cleanup_processes": ["BrownDust II.exe"],
            "rerun_timeout_sec": 1800,
        }

    if (folder / "data" / "apps").is_dir() or name_low.startswith("ok-"):
        tid = name_low.replace("-", "_")
        cleanup = ["HTGame.exe"] if "nte" in name_low else (["Client-Win64-Shipping.exe", "Wuthering Waves.exe"] if "ww" in name_low else [])
        sub_apps = [d for d in (folder / "data" / "apps").iterdir() if d.is_dir()] if (folder / "data" / "apps").is_dir() else []
        app_folder = sub_apps[0] if sub_apps else folder
        return tid, {
            "enabled": True,
            "schedule_time": "06:00",
            "display_name": folder.name,
            "adapter": "ok_script",
            "log_glob": str(app_folder / "working" / "logs" / "ok-script*.log"),
            "windows_task_name": "",
            "watch_processes": ["pythonw.exe", *cleanup],
            "cleanup_processes": cleanup,
            "rerun_timeout_sec": 1500,
        }

    log_glob = ""
    for sub in ("logs", "log", "debug"):
        if (folder / sub).is_dir():
            log_glob = str(folder / sub / "*.log")
            break
    tid = name_low.replace(" ", "_").replace("-", "_")
    return tid, {
        "enabled": True,
        "schedule_time": "08:00",
        "display_name": folder.name,
        "adapter": "generic",
        "log_glob": log_glob,
        "windows_task_name": "",
        "watch_processes": [],
        "cleanup_processes": [],
        "rerun_timeout_sec": 1500,
    }


class InspectThread(QThread):
    """Run orchestrator.py in background without freezing the UI."""

    line_ready = pyqtSignal(str)
    finished_code = pyqtSignal(int)

    def __init__(self, extra_args: list[str]) -> None:
        super().__init__()
        self.extra_args = extra_args

    def run(self) -> None:
        cmd = [sys.executable, str(BASE_DIR / "orchestrator.py"), *self.extra_args]
        proc = subprocess.Popen(
            cmd,
            cwd=str(BASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            self.line_ready.emit(line.rstrip())
        proc.wait()
        self.finished_code.emit(proc.returncode)


class MonitorPage(QWidget):
    """Master-Detail pure log monitor list and inline editor."""

    def __init__(self, main_win: "MainWindow") -> None:
        super().__init__(main_win)
        self.setObjectName("MonitorPage")
        self.main_win = main_win
        self.current_tid: str | None = None
        self.runner: InspectThread | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Header + action bar
        header = QHBoxLayout()
        tbox = QVBoxLayout()
        tbox.addWidget(SubtitleLabel("日誌監控清單", self))
        tbox.addWidget(CaptionLabel("不介入遊戲啟動，僅讀取各腳本今日 Log 並彙整推送戰報至 Discord", self))
        header.addLayout(tbox)
        header.addStretch(1)

        self.btn_pull_time = PushButton(FIF.DATE_TIME, "抓取系統排程時間", self)
        self.btn_inspect = PrimaryPushButton(FIF.SEARCH, "立即檢查並通知", self)
        self.btn_sync = PushButton(FIF.SYNC, "設定每日檢查時間", self)
        header.addWidget(self.btn_pull_time)
        header.addWidget(self.btn_inspect)
        header.addWidget(self.btn_sync)
        root.addLayout(header)

        split = QHBoxLayout()
        split.setSpacing(12)

        # Left: clean monitor table
        left_card = CardWidget(self)
        left_lay = QVBoxLayout(left_card)
        left_lay.setContentsMargins(12, 12, 12, 12)
        left_lay.setSpacing(8)

        bar = QHBoxLayout()
        self.btn_add = PushButton(FIF.ADD, "新增監控 (選資料夾)", self)
        self.btn_del = PushButton(FIF.DELETE, "移除選中", self)
        bar.addWidget(self.btn_add)
        bar.addStretch(1)
        bar.addWidget(self.btn_del)
        left_lay.addLayout(bar)

        self.table = TableWidget(self)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["參考時間", "狀態", "名稱", "日誌解析器", "Log 路徑"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        left_lay.addWidget(self.table)
        split.addWidget(left_card, 3)

        # Right: ultra-simple 5-field editor
        right_card = CardWidget(self)
        right_lay = QVBoxLayout(right_card)
        right_lay.setContentsMargins(16, 14, 16, 14)
        right_lay.setSpacing(10)

        right_lay.addWidget(StrongBodyLabel("監控項目設定", self))

        form = QFormLayout()
        form.setContentsMargins(0, 4, 0, 4)
        form.setSpacing(10)

        self.sw_enabled = SwitchButton(self)
        self.ed_time = LineEdit(self)
        self.ed_time.setPlaceholderText("24H 例如 06:05")
        self.ed_name = LineEdit(self)
        self.cb_adapter = ComboBox(self)
        self.cb_adapter.addItems(["generic", "ok_script", "march7th", "maa"])
        self.ed_log = LineEdit(self)
        self.ed_win_task = LineEdit(self)
        self.ed_win_task.setPlaceholderText("選填：用於失敗自動補跑")
        self.btn_browse_log = PushButton(FIF.FOLDER, "瀏覽", self)
        log_row = QHBoxLayout()
        log_row.addWidget(self.ed_log)
        log_row.addWidget(self.btn_browse_log)

        self.lbl_succ = BodyLabel("成功關鍵字", self)
        self.ed_succ = LineEdit(self)
        self.ed_succ.setPlaceholderText("逗號分隔，例如: 任務完成, Finished")
        self.lbl_err = BodyLabel("錯誤關鍵字", self)
        self.ed_err = LineEdit(self)
        self.ed_err.setPlaceholderText("逗號分隔，預設: ERROR, CRITICAL, Exception")

        form.addRow(BodyLabel("啟用監控", self), self.sw_enabled)
        form.addRow(BodyLabel("排程時間 (24H)", self), self.ed_time)
        form.addRow(BodyLabel("顯示名稱", self), self.ed_name)
        form.addRow(BodyLabel("日誌解析器", self), self.cb_adapter)
        form.addRow(self.lbl_succ, self.ed_succ)
        form.addRow(self.lbl_err, self.ed_err)
        form.addRow(BodyLabel("原排程名稱", self), self.ed_win_task)
        form.addRow(BodyLabel("Log 路徑", self), log_row)

        right_lay.addLayout(form)
        right_lay.addStretch(1)

        self.btn_save = PrimaryPushButton(FIF.SAVE, "套用修改", self)
        right_lay.addWidget(self.btn_save)
        split.addWidget(right_card, 2)
        root.addLayout(split, 1)

        # Bottom console
        console_card = CardWidget(self)
        c_lay = QVBoxLayout(console_card)
        c_lay.setContentsMargins(12, 8, 12, 8)
        c_lay.setSpacing(4)
        self.lbl_status = CaptionLabel("待命中", self)
        c_lay.addWidget(self.lbl_status)
        self.txt_console = PlainTextEdit(self)
        self.txt_console.setReadOnly(True)
        self.txt_console.setMaximumHeight(110)
        c_lay.addWidget(self.txt_console)
        root.addWidget(console_card)

        self.table.itemSelectionChanged.connect(self._on_select)
        self.cb_adapter.currentTextChanged.connect(self._toggle_generic)
        self.btn_add.clicked.connect(self._add_monitor)
        self.btn_del.clicked.connect(self._remove_selected)
        self.btn_browse_log.clicked.connect(self._browse_log)
        self.btn_save.clicked.connect(self._apply_editor)
        self.btn_pull_time.clicked.connect(self._pull_windows_times)
        self.btn_inspect.clicked.connect(self._run_inspect)
        self.btn_sync.clicked.connect(self._sync_inspect_schedule)

        self._toggle_generic(self.cb_adapter.currentText())
        self.refresh_table()

    def _toggle_generic(self, adapter_name: str) -> None:
        is_gen = adapter_name == "generic"
        self.lbl_succ.setVisible(is_gen)
        self.ed_succ.setVisible(is_gen)
        self.lbl_err.setVisible(is_gen)
        self.ed_err.setVisible(is_gen)

    def refresh_table(self, select_tid: str | None = None) -> None:
        tasks = self.main_win.cfg.get("tasks", {})
        sorted_items = sorted(tasks.items(), key=lambda kv: kv[1].get("schedule_time", "99:99"))
        self._row_ids = [tid for tid, _ in sorted_items]

        self.table.setRowCount(len(sorted_items))
        target_row = 0 if sorted_items else -1
        for r_idx, (tid, t) in enumerate(sorted_items):
            if tid == select_tid:
                target_row = r_idx
            vals = [
                t.get("schedule_time", "--:--"),
                "啟用" if t.get("enabled", True) else "停用",
                t.get("display_name", tid),
                t.get("adapter", "generic"),
                t.get("log_glob", ""),
            ]
            for c_idx, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c_idx in (0, 1, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r_idx, c_idx, item)

        if target_row >= 0:
            self.table.selectRow(target_row)

    def _on_select(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._row_ids):
            self.current_tid = None
            return
        tid = self._row_ids[row]
        self.current_tid = tid
        t = self.main_win.cfg["tasks"][tid]
        self.sw_enabled.setChecked(t.get("enabled", True))
        self.ed_time.setText(t.get("schedule_time", "08:00"))
        self.ed_name.setText(t.get("display_name", tid))
        self.cb_adapter.setCurrentText(t.get("adapter", "generic"))
        self.ed_succ.setText(", ".join(t.get("success_keywords", [])))
        self.ed_err.setText(", ".join(t.get("error_keywords", [])))
        self.ed_win_task.setText(t.get("windows_task_name", ""))
        self.ed_log.setText(t.get("log_glob", ""))
        self._toggle_generic(self.cb_adapter.currentText())

    def _browse_log(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "選擇 Log 檔案", "", "Log Files (*.log *.txt);;All Files (*)")
        if path:
            self.ed_log.setText(path)

    def _apply_editor(self) -> None:
        if not self.current_tid:
            return
        t = self.main_win.cfg["tasks"][self.current_tid]
        t["enabled"] = self.sw_enabled.isChecked()
        t["schedule_time"] = self.ed_time.text().strip() or "08:00"
        t["display_name"] = self.ed_name.text().strip() or self.current_tid
        t["adapter"] = self.cb_adapter.currentText()
        t["windows_task_name"] = self.ed_win_task.text().strip()
        t["log_glob"] = self.ed_log.text().strip()

        succ = [k.strip() for k in self.ed_succ.text().split(",") if k.strip()]
        errs = [k.strip() for k in self.ed_err.text().split(",") if k.strip()]
        if succ:
            t["success_keywords"] = succ
        else:
            t.pop("success_keywords", None)
        if errs:
            t["error_keywords"] = errs
        else:
            t.pop("error_keywords", None)

        self.main_win.save_cfg()
        self.refresh_table(self.current_tid)
        InfoBar.success("已儲存", f"已更新「{t['display_name']}」監控設定。", parent=self, position=InfoBarPosition.TOP)

    def _add_monitor(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "選擇腳本所在資料夾 (自動識別 Log 路徑)")
        if not folder:
            return
        p = Path(folder)
        base_id, detected = detect_monitor_template(p)
        tid = base_id
        idx = 2
        while tid in self.main_win.cfg["tasks"]:
            tid = f"{base_id}_{idx}"
            idx += 1
        self.main_win.cfg["tasks"][tid] = detected
        self.main_win.save_cfg()
        self.refresh_table(tid)
        InfoBar.success("已加入監控", f"已識別「{detected['display_name']}」({detected['adapter']})。", parent=self, position=InfoBarPosition.TOP)

    def _remove_selected(self) -> None:
        if not self.current_tid:
            return
        self.main_win.cfg["tasks"].pop(self.current_tid, None)
        self.main_win.save_cfg()
        self.refresh_table()

    def _pull_windows_times(self) -> None:
        """Auto-detect each script's trigger time from Windows Task Scheduler."""
        ps_cmd = (
            "Get-ScheduledTask | Where-Object {$_.TaskPath -notmatch '\\\\Microsoft\\\\'} | "
            "ForEach-Object { "
            "$tr = @($_.Triggers | ForEach-Object { $_.StartBoundary }) -join ','; "
            "$act = @($_.Actions | ForEach-Object { \"$($_.Execute) $($_.Arguments)\" }) -join ';'; "
            "[PSCustomObject]@{ TaskName=$_.TaskName; FullName=($_.TaskPath + $_.TaskName); Triggers=$tr; Action=$act } "
            "} | ConvertTo-Json -Depth 3"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0 or not res.stdout.strip():
            InfoBar.error("讀取失敗", "無法讀取 Windows 工作排程器。", parent=self, position=InfoBarPosition.TOP)
            return

        win_tasks = json.loads(res.stdout)
        if isinstance(win_tasks, dict):
            win_tasks = [win_tasks]

        updated = 0
        for tid, t in self.main_win.cfg["tasks"].items():
            log_glob = t.get("log_glob", "")
            hints = [tid.lower(), (t.get("display_name") or "").lower()]
            if log_glob:
                p = Path(log_glob)
                for anc in (p.parent.parent, p.parent.parent.parent):
                    if anc.name and anc.name.lower() not in ("userdata", "logs", "debug", ""):
                        hints.append(anc.name.lower())

            for wt in win_tasks:
                act = (wt.get("Action") or "").lower()
                tname_low = (wt.get("TaskName") or "").lower()
                if any(h and (h in act or h in tname_low) for h in hints):
                    full_tn = (wt.get("FullName") or wt.get("TaskName") or "").lstrip("\\")
                    t["windows_task_name"] = full_tn
                    times = re.findall(r"T(\d{2}:\d{2}):\d{2}", wt.get("Triggers") or "")
                    if times:
                        t["schedule_time"] = times[0]
                        updated += 1
                    break

        self.main_win.save_cfg()
        self.refresh_table(self.current_tid)
        InfoBar.success("時間已更新", f"已從系統排程抓回 {updated} 個腳本的自動啟動時間。", parent=self, position=InfoBarPosition.TOP)

    def _run_inspect(self) -> None:
        if self.runner and self.runner.isRunning():
            return
        self.txt_console.clear()
        self.lbl_status.setText("正在檢查今日日誌並發送通知...")
        self.runner = InspectThread(["--no-heal"])
        self.runner.line_ready.connect(self.txt_console.appendPlainText)
        self.runner.finished_code.connect(self._on_done)
        self.runner.start()

    def _on_done(self, rc: int) -> None:
        self.lbl_status.setText(f"巡檢完成 (Exit Code = {rc})")
        self.main_win.history_page.reload_report()

    def _sync_inspect_schedule(self) -> None:
        cur = self.main_win.cfg.get("inspect_time", "09:00")
        inspect_time, ok = QInputDialog.getText(
            self,
            "設定每日日誌巡檢時間",
            "請問每天幾點掃描今日日誌並發送 Discord 戰報？(24H HH:MM)",
            text=cur,
        )
        if not ok or not inspect_time.strip():
            return

        inspect_time = inspect_time.strip()
        self.main_win.cfg["inspect_time"] = inspect_time
        self.main_win.save_cfg()

        py = sys.executable.replace("python.exe", "pythonw.exe")
        if not Path(py).is_file():
            py = sys.executable
        script = str(BASE_DIR / "orchestrator.py")
        args = f'"{script}"'

        auto_rerun = self.main_win.cfg.get("auto_rerun_on_fail", True)
        run_level = "Highest" if auto_rerun else "Limited"
        ps_cmd = (
            f"$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel {run_level}; "
            "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3); "
            f'$act = New-ScheduledTaskAction -Execute "{py}" -Argument \'{args}\' -WorkingDirectory "{BASE_DIR}"; '
            f'$trg = New-ScheduledTaskTrigger -Daily -At "{inspect_time}"; '
            'Register-ScheduledTask -TaskName "GachaOrchestrator_Inspect" -Action $act -Trigger $trg -Principal $principal -Settings $settings -Force | Out-Null'
        )
        res = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd], capture_output=True, text=True)
        if res.returncode == 0:
            InfoBar.success("巡檢排程已建立", f"每日 {inspect_time} 自動檢查日誌（權限：{run_level}）", duration=5000, parent=self, position=InfoBarPosition.TOP)
        else:
            InfoBar.error("權限不足", "已開啟自動補跑需以管理員權限建立排程，請對桌面捷徑按右鍵「以系統管理員身分執行」。", duration=6000, parent=self, position=InfoBarPosition.TOP)


class HistoryPage(QWidget):
    """Latest inspection report and 1-click diagnostic bundle export."""

    def __init__(self, main_win: "MainWindow") -> None:
        super().__init__(main_win)
        self.setObjectName("HistoryPage")
        self._build_ui()
        self.reload_report()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        top = QHBoxLayout()
        tbox = QVBoxLayout()
        tbox.addWidget(SubtitleLabel("巡檢紀錄與診斷匯出", self))
        tbox.addWidget(CaptionLabel("出問題時可直接匯出診斷包（自動排除 Webhook 密鑰），傳給開發者排查", self))
        top.addLayout(tbox)
        top.addStretch(1)
        self.btn_refresh = PushButton(FIF.SYNC, "重新整理", self)
        self.btn_export = PrimaryPushButton(FIF.SHARE, "匯出診斷日誌包 (.zip)", self)
        top.addWidget(self.btn_refresh)
        top.addWidget(self.btn_export)
        root.addLayout(top)

        self.lbl_summary = StrongBodyLabel("尚無巡檢紀錄", self)
        root.addWidget(self.lbl_summary)

        self.txt_report = PlainTextEdit(self)
        self.txt_report.setReadOnly(True)
        root.addWidget(self.txt_report, 1)

        self.btn_refresh.clicked.connect(self.reload_report)
        self.btn_export.clicked.connect(self._export_bundle)

    def reload_report(self) -> None:
        report_file = REPORTS_DIR / "daily_report.json"
        if not report_file.is_file():
            self.lbl_summary.setText("尚未執行過日誌巡檢")
            self.txt_report.setPlainText("")
            return
        data = json.loads(report_file.read_text(encoding="utf-8"))
        self.lbl_summary.setText(
            f"上次巡檢：{data.get('started_at_short')}｜正常完成 {data.get('ok_count')}/{len(data.get('results', []))}"
        )
        lines = []
        for r in data.get("results", []):
            lines.append(f"[{r['status']}] {r['name']}")
            if r.get("last_stage"):
                lines.append(f"  最後階段: {r['last_stage']}")
            for e in r.get("errors", []):
                lines.append(f"  錯誤: {e}")
        self.txt_report.setPlainText("\n".join(lines))

    def _export_bundle(self) -> None:
        zip_path = export_diagnostic_bundle()
        subprocess.Popen(["explorer", "/select,", str(zip_path)])
        InfoBar.success("匯出完成", f"已產生診斷包：{zip_path.name}（已開啟資料夾）", duration=5000, parent=self, position=InfoBarPosition.TOP)


class SettingsPage(QWidget):
    """Discord Webhook and auto-update settings."""

    def __init__(self, main_win: "MainWindow") -> None:
        super().__init__(main_win)
        self.setObjectName("SettingsPage")
        self.main_win = main_win
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        root.addWidget(SubtitleLabel("通知與更新設定", self))

        card = CardWidget(self)
        clay = QVBoxLayout(card)
        clay.setContentsMargins(16, 14, 16, 14)
        clay.setSpacing(10)
        clay.addWidget(StrongBodyLabel("Discord Webhook 通知（單向推播）", self))
        clay.addWidget(CaptionLabel("只需貼上你自己 Discord 頻道的 Webhook URL，不需申請 Bot。", self))

        self.ed_webhook = LineEdit(self)
        self.ed_webhook.setText(os.environ.get("DISCORD_WEBHOOK_URL", ""))
        self.ed_webhook.setPlaceholderText("https://discord.com/api/webhooks/...")
        clay.addWidget(self.ed_webhook)

        row = QHBoxLayout()
        self.btn_save = PrimaryPushButton(FIF.SAVE, "儲存設定", self)
        self.btn_test = PushButton(FIF.SEND, "測試發送", self)
        row.addWidget(self.btn_save)
        row.addWidget(self.btn_test)
        row.addStretch(1)
        clay.addLayout(row)
        root.addWidget(card)

        upd_card = CardWidget(self)
        ulay = QVBoxLayout(upd_card)
        ulay.setContentsMargins(16, 14, 16, 14)
        ulay.setSpacing(10)
        ulay.addWidget(StrongBodyLabel("巡檢與自動補跑策略", self))
        self.sw_auto_rerun = SwitchButton(self)
        self.sw_auto_rerun.setChecked(self.main_win.cfg.get("auto_rerun_on_fail", True))
        self.sw_auto_rerun.setOnText("失敗時自動透過原排程串行補跑 1 次 (需最高權限排程)")
        self.sw_auto_rerun.setOffText("僅檢查日誌並通知，不自動補跑")
        self.sw_auto_rerun.checkedChanged.connect(self._toggle_auto_rerun)
        ulay.addWidget(self.sw_auto_rerun)
        root.addWidget(upd_card)

        ver_card = CardWidget(self)
        vlay = QVBoxLayout(ver_card)
        vlay.setContentsMargins(16, 14, 16, 14)
        vlay.setSpacing(10)
        vlay.addWidget(StrongBodyLabel(f"版本與自動更新（目前版本 v{get_local_version()}）", self))
        vlay.addWidget(CaptionLabel("從 GitHub 自動拉取最新程式碼與範本，個人 .env、tasks.json 與歷史紀錄會完整保留。", self))
        urow = QHBoxLayout()
        self.btn_check_update = PushButton(FIF.UPDATE, "檢查並更新", self)
        urow.addWidget(self.btn_check_update)
        urow.addStretch(1)
        vlay.addLayout(urow)
        root.addWidget(ver_card)
        root.addStretch(1)

        self.btn_save.clicked.connect(self._save_webhook)
        self.btn_test.clicked.connect(self._test_webhook)
        self.btn_check_update.clicked.connect(self._check_update)

    def _toggle_auto_rerun(self, checked: bool) -> None:
        self.main_win.cfg["auto_rerun_on_fail"] = checked
        self.main_win.save_cfg()
        InfoBar.success("已更新", "已切換自動補跑設定（請重新同步每日檢查排程以套用權限）。", parent=self, position=InfoBarPosition.TOP)

    def _save_webhook(self) -> None:
        url = self.ed_webhook.text().strip()
        ENV_PATH.write_text(f"DISCORD_WEBHOOK_URL={url}\n", encoding="utf-8")
        os.environ["DISCORD_WEBHOOK_URL"] = url
        InfoBar.success("已儲存", "Discord Webhook URL 已更新。", parent=self, position=InfoBarPosition.TOP)

    def _test_webhook(self) -> None:
        url = self.ed_webhook.text().strip()
        if not url:
            InfoBar.warning("未填寫", "請先貼上 Discord Webhook URL。", parent=self, position=InfoBarPosition.TOP)
            return
        self._save_webhook()
        sample = {
            "profile": "webhook-test",
            "webhook_username": self.main_win.cfg.get("webhook_username", "二遊腳本監督員"),
            "started_at_short": "測試",
            "finished_at_short": "成功",
            "total_duration_sec": 1,
            "ok_count": 1,
            "results": [{"name": "Webhook 連線測試", "status": "OK", "attempts": 1, "duration_sec": 1, "errors": []}],
        }
        if send_discord_webhook(url, sample):
            InfoBar.success("發送成功", "請到 Discord 頻道確認測試訊息。", parent=self, position=InfoBarPosition.TOP)
        else:
            InfoBar.error("發送失敗", "請檢查 Webhook URL 是否正確。", parent=self, position=InfoBarPosition.TOP)

    def _check_update(self) -> None:
        avail, local_v, remote_v = has_update()
        if remote_v is None:
            InfoBar.warning("無法連線", "無法連上 GitHub 檢查版本，請確認網路連線。", parent=self, position=InfoBarPosition.TOP)
            return
        if not avail:
            InfoBar.success("已是最新版本", f"目前版本 v{local_v} 已是最新。", parent=self, position=InfoBarPosition.TOP)
            return
        ok, msg = apply_update()
        if ok:
            InfoBar.success("更新完成", f"{msg}（重啟控制台即可生效）", duration=6000, parent=self, position=InfoBarPosition.TOP)
        else:
            InfoBar.error("更新失敗", msg, duration=6000, parent=self, position=InfoBarPosition.TOP)


class MainWindow(FluentWindow):
    """Main Win11 Fluent application window."""

    def __init__(self) -> None:
        super().__init__()
        ensure_local_files()
        load_env(ENV_PATH)
        self.cfg = json.loads(TASKS_PATH.read_text(encoding="utf-8"))

        self.setWindowTitle("GachaOrchestrator")
        self.resize(1020, 650)

        self.monitor_page = MonitorPage(self)
        self.history_page = HistoryPage(self)
        self.settings_page = SettingsPage(self)

        self.addSubInterface(self.monitor_page, FIF.CALENDAR, "日誌監控")
        self.addSubInterface(self.history_page, FIF.HISTORY, "巡檢紀錄與匯出")
        self.addSubInterface(self.settings_page, FIF.SETTING, "通知與更新", position=NavigationItemPosition.BOTTOM)

    def save_cfg(self) -> None:
        TASKS_PATH.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    from PyQt5.QtWidgets import QApplication

    setTheme(Theme.AUTO)
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())
