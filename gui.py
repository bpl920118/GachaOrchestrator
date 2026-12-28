"""GachaOrchestrator Win11 Fluent Design GUI (PyQt5 + PyQt-Fluent-Widgets)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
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
    ScrollArea,
    SpinBox,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TableWidget,
    Theme,
    ToolButton,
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


def detect_task_template(exe_path: Path) -> tuple[str, dict]:
    """Auto-detect known gacha automation tools and fill CLI, logs, and cleanup rules."""
    stem = exe_path.stem.lower()
    root = exe_path.parent

    # 1. ok-script family (ok-nte, ok-ww, ok-sp, yes-bd2)
    apps_dir = root / "data" / "apps"
    if apps_dir.is_dir():
        sub_apps = [d for d in apps_dir.iterdir() if d.is_dir()]
        if sub_apps:
            app_dir = sub_apps[0]
            pyw = app_dir / "python" / "pythonw.exe"
            working = app_dir / "working"
            main_py = working / "main.py"
            if pyw.is_file() and main_py.is_file():
                app_name = app_dir.name.lower()
                if "ok-ww" in app_name or "ok-ww" in stem:
                    return "ok_ww", {
                        "enabled": True,
                        "display_name": "OK-WW",
                        "cmd": [str(pyw), "main.py", "-t", "src.task.DailyTask.DailyTask", "-e"],
                        "cwd": str(working),
                        "wait_mode": "process_exit",
                        "timeout_sec": 1800,
                        "min_valid_sec": 180,
                        "max_retries": 1,
                        "retry_delay_sec": 60,
                        "retry_on_keywords": ["更新", "重启", "restart"],
                        "cleanup_processes": ["Client-Win64-Shipping.exe", "Wuthering Waves.exe"],
                        "adapter": "ok_script",
                        "log_glob": str(root / "logs" / "app.*"),
                    }
                if "ok-nte" in app_name or "ok-nte" in stem:
                    return "ok_nte", {
                        "enabled": True,
                        "display_name": "OK-NTE",
                        "cmd": [str(pyw), "main.py", "-t", "src.tasks.daily.DailyRoutineTask.DailyRoutineTask", "-e"],
                        "cwd": str(working),
                        "wait_mode": "process_exit",
                        "timeout_sec": 1500,
                        "min_valid_sec": 120,
                        "max_retries": 1,
                        "retry_delay_sec": 30,
                        "cleanup_processes": ["NTE.exe"],
                        "adapter": "ok_script",
                        "log_glob": str(root / "logs" / "app.*"),
                    }
                if "yes-bd2" in app_name or "yes-bd2" in stem:
                    return "yes_bd2", {
                        "enabled": True,
                        "display_name": "yes-bd2",
                        "cmd": [str(pyw), "-E", "-s", str(main_py), "--scheduled-start"],
                        "cwd": str(working),
                        "wait_mode": "process_exit",
                        "timeout_sec": 1800,
                        "min_valid_sec": 120,
                        "max_retries": 1,
                        "retry_delay_sec": 30,
                        "cleanup_processes": ["BrownDust II.exe"],
                        "adapter": "ok_script",
                        "log_glob": str(root / "logs" / "app.*.txt"),
                    }
                if "ok-sp" in app_name or "ok-sp" in stem:
                    return "ok_sp", {
                        "enabled": True,
                        "display_name": "ok-sp",
                        "cmd": [str(pyw), "main.py", "-t", "DailyUnifiedTask", "-e"],
                        "cwd": str(working),
                        "wait_mode": "process_exit",
                        "timeout_sec": 1800,
                        "min_valid_sec": 120,
                        "max_retries": 1,
                        "retry_delay_sec": 30,
                        "cleanup_processes": ["SilverPalace.exe"],
                        "adapter": "ok_script",
                        "log_glob": str(root / "logs" / "app.*"),
                    }

    # 2. March7th Assistant
    if "march7th" in stem or stem == "m7a":
        m7a = root / "m7a.exe"
        if m7a.is_file():
            cmd = [str(m7a), "--non-interactive", "--after-finish", "Exit"]
        else:
            assistant = root / "March7th Assistant.exe"
            cmd = [str(assistant if assistant.is_file() else exe_path), "--autostart"]
        return "march7th", {
            "enabled": True,
            "display_name": "March7th",
            "cmd": cmd,
            "cwd": str(root),
            "wait_mode": "process_exit",
            "timeout_sec": 5400,
            "max_retries": 0,
            "cleanup_processes": ["StarRail.exe", "March7th Assistant.exe", "m7a.exe"],
            "adapter": "march7th",
            "log_glob": str(root / "userdata" / "logs" / "20*.log"),
        }

    # 3. MaaEnd & MAA
    if "maaend" in stem:
        return "maa_end", {
            "enabled": True,
            "display_name": "MaaEnd",
            "cmd": [str(exe_path), "--autostart"],
            "cwd": str(root),
            "wait_mode": "log_sentinel",
            "timeout_sec": 1800,
            "max_retries": 0,
            "cleanup_processes": ["MaaEnd.exe", "Endfield.exe"],
            "adapter": "maa",
            "log_glob": str(root / "debug" / "*.log"),
        }
    if stem == "maa":
        return "maa", {
            "enabled": True,
            "display_name": "MAA",
            "cmd": [str(exe_path)],
            "cwd": str(root),
            "wait_mode": "log_sentinel",
            "timeout_sec": 1800,
            "max_retries": 0,
            "cleanup_processes": ["MAA.exe"],
            "adapter": "maa",
            "log_glob": str(root / "debug" / "asst.log"),
        }

    # 4. Generic fallback
    log_glob = ""
    for candidate in ("logs", "log", "debug"):
        if (root / candidate).is_dir():
            log_glob = str(root / candidate / "*.log")
            break
    tid = stem.replace(" ", "_").replace("-", "_")
    return tid, {
        "enabled": True,
        "display_name": exe_path.stem,
        "cmd": [str(exe_path)],
        "cwd": str(root),
        "wait_mode": "process_exit",
        "timeout_sec": 1800,
        "max_retries": 1,
        "cleanup_processes": [exe_path.name],
        "adapter": "generic",
        "log_glob": log_glob,
    }


class RunnerThread(QThread):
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


class SchedulePage(QWidget):
    """Master-Detail 24H schedule editor and runner."""

    def __init__(self, main_win: "MainWindow") -> None:
        super().__init__(main_win)
        self.setObjectName("SchedulePage")
        self.main_win = main_win
        self.current_selection: tuple[str, str] | None = None
        self.runner: RunnerThread | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # Header + action bar
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.addWidget(SubtitleLabel("24 小時制排程總表", self))
        title_box.addWidget(CaptionLabel("同時段由上往下依序接力執行，確保前景視窗不互搶", self))
        header.addLayout(title_box)
        header.addStretch(1)

        self.btn_dry = PushButton(FIF.CHECKBOX, "檢查路徑", self)
        self.btn_inspect = PrimaryPushButton(FIF.SEARCH, "巡檢今日日誌", self)
        self.btn_rerun = PushButton(FIF.PLAY, "原排程重跑", self)
        self.btn_run_slot = PushButton(FIF.PLAY_SOLID, "接力執行時段", self)
        self.btn_sync = PushButton(FIF.SYNC, "同步巡檢排程", self)
        header.addWidget(self.btn_dry)
        header.addWidget(self.btn_inspect)
        header.addWidget(self.btn_rerun)
        header.addWidget(self.btn_run_slot)
        header.addWidget(self.btn_sync)
        root.addLayout(header)

        # Master-Detail split
        split = QHBoxLayout()
        split.setSpacing(12)

        # Left: table + list controls
        left_card = CardWidget(self)
        left_lay = QVBoxLayout(left_card)
        left_lay.setContentsMargins(12, 12, 12, 12)
        left_lay.setSpacing(8)

        bar = QHBoxLayout()
        self.btn_up = ToolButton(FIF.UP, self)
        self.btn_up.setToolTip("上移")
        self.btn_down = ToolButton(FIF.DOWN, self)
        self.btn_down.setToolTip("下移")
        self.btn_add = PushButton(FIF.ADD, "新增腳本", self)
        self.btn_dup = PushButton(FIF.COPY, "加排他時", self)
        self.btn_del = PushButton(FIF.DELETE, "移除", self)
        bar.addWidget(self.btn_up)
        bar.addWidget(self.btn_down)
        bar.addSpacing(6)
        bar.addWidget(self.btn_add)
        bar.addWidget(self.btn_dup)
        bar.addStretch(1)
        bar.addWidget(self.btn_del)
        left_lay.addLayout(bar)

        self.table = TableWidget(self)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["24H 時間", "棒次", "狀態", "遊戲 / 工具", "超時 / 重試"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        left_lay.addWidget(self.table)
        split.addWidget(left_card, 3)

        # Right: inline detail editor
        right_card = CardWidget(self)
        right_lay = QVBoxLayout(right_card)
        right_lay.setContentsMargins(16, 14, 16, 14)
        right_lay.setSpacing(10)

        right_lay.addWidget(StrongBodyLabel("選中項目設定", self))

        scroll = ScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea{background: transparent; border: none;}")
        form_host = QWidget()
        form_host.setStyleSheet("background: transparent;")
        form = QFormLayout(form_host)
        form.setContentsMargins(0, 4, 4, 4)
        form.setSpacing(8)

        self.sw_enabled = SwitchButton(self)
        self.ed_time = LineEdit(self)
        self.ed_time.setPlaceholderText("HH:MM 例如 05:05")
        self.ed_name = LineEdit(self)
        self.ed_exe = LineEdit(self)
        self.btn_browse_exe = PushButton(FIF.FOLDER, "瀏覽", self)
        exe_row = QHBoxLayout()
        exe_row.addWidget(self.ed_exe)
        exe_row.addWidget(self.btn_browse_exe)

        self.ed_args = LineEdit(self)
        self.ed_cwd = LineEdit(self)
        self.cb_wait = ComboBox(self)
        self.cb_wait.addItems(["process_exit", "watch_process", "log_sentinel"])
        self.cb_adapter = ComboBox(self)
        self.cb_adapter.addItems(["generic", "ok_script", "march7th", "maa"])
        self.sp_timeout = SpinBox(self)
        self.sp_timeout.setRange(1, 240)
        self.sp_retries = SpinBox(self)
        self.sp_retries.setRange(0, 5)
        self.ed_cleanup = LineEdit(self)
        self.ed_win_task = LineEdit(self)
        self.ed_win_task.setPlaceholderText("選填：該工具原本的 Windows 排程名稱")
        self.ed_log = LineEdit(self)
        self.lbl_success_kws = BodyLabel("成功關鍵字", self)
        self.ed_success_kws = LineEdit(self)
        self.ed_success_kws.setPlaceholderText("逗號分隔，例如: 任務完成, Finished")
        self.lbl_error_kws = BodyLabel("錯誤關鍵字", self)
        self.ed_error_kws = LineEdit(self)
        self.ed_error_kws.setPlaceholderText("逗號分隔，預設: ERROR, CRITICAL, Exception")

        form.addRow(BodyLabel("啟用", self), self.sw_enabled)
        form.addRow(BodyLabel("時段 (24H)", self), self.ed_time)
        form.addRow(BodyLabel("顯示名稱", self), self.ed_name)
        form.addRow(BodyLabel("執行檔", self), exe_row)
        form.addRow(BodyLabel("啟動參數", self), self.ed_args)
        form.addRow(BodyLabel("工作目錄", self), self.ed_cwd)
        form.addRow(BodyLabel("結束偵測", self), self.cb_wait)
        form.addRow(BodyLabel("日誌解析", self), self.cb_adapter)
        form.addRow(self.lbl_success_kws, self.ed_success_kws)
        form.addRow(self.lbl_error_kws, self.ed_error_kws)
        form.addRow(BodyLabel("超時 (分)", self), self.sp_timeout)
        form.addRow(BodyLabel("失敗重試", self), self.sp_retries)
        form.addRow(BodyLabel("清理進程", self), self.ed_cleanup)
        form.addRow(BodyLabel("原排程名稱", self), self.ed_win_task)
        form.addRow(BodyLabel("Log 路徑", self), self.ed_log)

        self.cb_adapter.currentTextChanged.connect(self._toggle_generic_fields)
        self._toggle_generic_fields(self.cb_adapter.currentText())

        scroll.setWidget(form_host)
        right_lay.addWidget(scroll, 1)

        self.btn_save_item = PrimaryPushButton(FIF.SAVE, "套用修改", self)
        right_lay.addWidget(self.btn_save_item)
        split.addWidget(right_card, 2)
        root.addLayout(split, 1)

        # Bottom compact console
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

        # Wire events
        self.table.itemSelectionChanged.connect(self._on_select)
        self.btn_up.clicked.connect(lambda: self._move(-1))
        self.btn_down.clicked.connect(lambda: self._move(1))
        self.btn_add.clicked.connect(self._add_new_task)
        self.btn_dup.clicked.connect(self._duplicate_slot)
        self.btn_del.clicked.connect(self._remove_selected)
        self.btn_browse_exe.clicked.connect(self._browse_exe)
        self.btn_save_item.clicked.connect(self._apply_editor)
        self.btn_dry.clicked.connect(self._dry_run)
        self.btn_inspect.clicked.connect(self._inspect_today)
        self.btn_rerun.clicked.connect(self._rerun_selected)
        self.btn_run_slot.clicked.connect(self._run_slot)
        self.btn_sync.clicked.connect(self._sync_schedules)

        self.refresh_table()

    def _sorted_profiles(self) -> list[tuple[str, str]]:
        schedules = self.main_win.cfg.setdefault("schedules", {})
        profiles = self.main_win.cfg.setdefault("profiles", {})
        items = [(schedules.get(p, "99:99"), p) for p in profiles]
        items.sort(key=lambda x: x[0])
        return items

    def refresh_table(self, select_key: tuple[str, str] | None = None) -> None:
        self._row_keys: list[tuple[str, str]] = []
        profiles = self.main_win.cfg.get("profiles", {})
        tasks = self.main_win.cfg.get("tasks", {})

        rows = []
        for st, prof in self._sorted_profiles():
            for idx, tid in enumerate(profiles.get(prof, []), 1):
                t = tasks.get(tid)
                if t:
                    rows.append((st, idx, prof, tid, t))

        self.table.setRowCount(len(rows))
        target_row = 0 if rows else -1
        for r_idx, (st, order_idx, prof, tid, t) in enumerate(rows):
            self._row_keys.append((prof, tid))
            if select_key == (prof, tid):
                target_row = r_idx
            status_txt = "啟用" if t.get("enabled", True) else "停用"
            t_min = int(t.get("timeout_sec", 1800) / 60)
            retries = t.get("max_retries", 0)
            vals = [st, str(order_idx), status_txt, t.get("display_name", tid), f"{t_min}m / {retries}次"]
            for c_idx, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c_idx in (0, 1, 2, 4):
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r_idx, c_idx, item)

        if target_row >= 0:
            self.table.selectRow(target_row)

    def _toggle_generic_fields(self, adapter_name: str) -> None:
        is_generic = adapter_name == "generic"
        self.lbl_success_kws.setVisible(is_generic)
        self.ed_success_kws.setVisible(is_generic)
        self.lbl_error_kws.setVisible(is_generic)
        self.ed_error_kws.setVisible(is_generic)

    def _on_select(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._row_keys):
            self.current_selection = None
            return
        prof, tid = self._row_keys[row]
        self.current_selection = (prof, tid)
        t = self.main_win.cfg["tasks"][tid]
        cmd = t.get("cmd", [])

        self.sw_enabled.setChecked(t.get("enabled", True))
        self.ed_time.setText(self.main_win.cfg["schedules"].get(prof, "05:05"))
        self.ed_name.setText(t.get("display_name", tid))
        self.ed_exe.setText(cmd[0] if cmd else "")
        self.ed_args.setText(" ".join(cmd[1:]) if len(cmd) > 1 else "")
        self.ed_cwd.setText(t.get("cwd", ""))
        self.cb_wait.setCurrentText(t.get("wait_mode", "process_exit"))
        self.cb_adapter.setCurrentText(t.get("adapter", "generic"))
        self.ed_success_kws.setText(", ".join(t.get("success_keywords", [])))
        self.ed_error_kws.setText(", ".join(t.get("error_keywords", [])))
        self._toggle_generic_fields(self.cb_adapter.currentText())
        self.sp_timeout.setValue(max(1, int(t.get("timeout_sec", 1800) / 60)))
        self.sp_retries.setValue(int(t.get("max_retries", 0)))
        self.ed_cleanup.setText(", ".join(t.get("cleanup_processes", [])))
        self.ed_win_task.setText(t.get("windows_task_name", ""))
        self.ed_log.setText(t.get("log_glob", ""))

    def _browse_exe(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "選擇腳本執行檔", "", "Executable (*.exe);;All Files (*)")
        if path:
            p = Path(path)
            self.ed_exe.setText(str(p))
            if not self.ed_cwd.text().strip():
                self.ed_cwd.setText(str(p.parent))

    def _apply_editor(self) -> None:
        if not self.current_selection:
            return
        prof, tid = self.current_selection
        exe = self.ed_exe.text().strip()
        if not exe:
            InfoBar.warning("欄位不完整", "執行檔路徑不可為空。", parent=self, position=InfoBarPosition.TOP)
            return

        t = self.main_win.cfg["tasks"][tid]
        args = [a for a in self.ed_args.text().strip().split() if a]
        t["enabled"] = self.sw_enabled.isChecked()
        t["display_name"] = self.ed_name.text().strip() or tid
        t["cmd"] = [exe, *args]
        t["cwd"] = self.ed_cwd.text().strip()
        t["wait_mode"] = self.cb_wait.currentText()
        t["adapter"] = self.cb_adapter.currentText()
        t["timeout_sec"] = self.sp_timeout.value() * 60
        t["max_retries"] = self.sp_retries.value()
        t["cleanup_processes"] = [c.strip() for c in self.ed_cleanup.text().split(",") if c.strip()]
        t["windows_task_name"] = self.ed_win_task.text().strip()
        t["log_glob"] = self.ed_log.text().strip()
        succ = [k.strip() for k in self.ed_success_kws.text().split(",") if k.strip()]
        errs = [k.strip() for k in self.ed_error_kws.text().split(",") if k.strip()]
        if succ:
            t["success_keywords"] = succ
        else:
            t.pop("success_keywords", None)
        if errs:
            t["error_keywords"] = errs
        else:
            t.pop("error_keywords", None)

        new_time = self.ed_time.text().strip()
        if new_time:
            self.main_win.cfg["schedules"][prof] = new_time

        self.main_win.save_cfg()
        self.refresh_table((prof, tid))
        InfoBar.success("已儲存", f"已更新「{t['display_name']}」設定", parent=self, position=InfoBarPosition.TOP)

    def _move(self, delta: int) -> None:
        if not self.current_selection:
            return
        prof, tid = self.current_selection
        order = self.main_win.cfg["profiles"][prof]
        i = order.index(tid)
        j = i + delta
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
            self.main_win.save_cfg()
            self.refresh_table((prof, tid))

    def _add_new_task(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "選擇要加入的新腳本 (.exe)", "", "Executable (*.exe);;All Files (*)")
        if not path:
            return
        p = Path(path)
        base_id, detected = detect_task_template(p)
        tid = base_id
        idx = 2
        while tid in self.main_win.cfg["tasks"]:
            tid = f"{base_id}_{idx}"
            idx += 1

        self.main_win.cfg["tasks"][tid] = detected
        prof = self.current_selection[0] if self.current_selection else "morning"
        self.main_win.cfg["profiles"].setdefault(prof, []).append(tid)
        self.main_win.save_cfg()
        self.refresh_table((prof, tid))
        InfoBar.success(
            "已自動偵測並加入",
            f"已識別「{detected['display_name']}」({detected['adapter']})，參數與 Log 路徑已自動帶入。",
            duration=4000,
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def _duplicate_slot(self) -> None:
        if not self.current_selection:
            return
        _, tid = self.current_selection
        from PyQt5.QtWidgets import QInputDialog

        time_str, ok = QInputDialog.getText(self, "加排另一時段", "輸入 24H 時間 (例如 16:00 或 22:00)：", text="16:00")
        if not ok or not time_str.strip():
            return
        time_str = time_str.strip()
        schedules = self.main_win.cfg.setdefault("schedules", {})
        profiles = self.main_win.cfg.setdefault("profiles", {})
        target_prof = next((p for p, t in schedules.items() if t == time_str), None)
        if not target_prof:
            target_prof = f"slot_{time_str.replace(':', '')}"
            schedules[target_prof] = time_str
            profiles[target_prof] = []
        if tid not in profiles[target_prof]:
            profiles[target_prof].append(tid)
        self.main_win.save_cfg()
        self.refresh_table((target_prof, tid))
        InfoBar.success("已加排", f"已排入 {time_str} 時段", parent=self, position=InfoBarPosition.TOP)

    def _remove_selected(self) -> None:
        if not self.current_selection:
            return
        prof, tid = self.current_selection
        order = self.main_win.cfg["profiles"].get(prof, [])
        if tid in order:
            order.remove(tid)
        self.main_win.save_cfg()
        self.refresh_table()

    def _dry_run(self) -> None:
        prof = self.current_selection[0] if self.current_selection else "morning"
        self._start_runner(["--profile", prof, "--dry-run"])

    def _inspect_today(self) -> None:
        prof = self.current_selection[0] if self.current_selection else "morning"
        self._start_runner(["--profile", prof, "--inspect"])

    def _rerun_selected(self) -> None:
        if not self.current_selection:
            return
        self._start_runner(["--rerun", self.current_selection[1]])

    def _run_slot(self) -> None:
        prof = self.current_selection[0] if self.current_selection else "morning"
        self._start_runner(["--profile", prof])

    def _start_runner(self, args: list[str]) -> None:
        if self.runner and self.runner.isRunning():
            InfoBar.warning("執行中", "已有任務正在運行，請稍候。", parent=self, position=InfoBarPosition.TOP)
            return
        self.txt_console.clear()
        self.lbl_status.setText(f"執行中：{' '.join(args)}")
        self.runner = RunnerThread(args)
        self.runner.line_ready.connect(self.txt_console.appendPlainText)
        self.runner.finished_code.connect(self._on_runner_done)
        self.runner.start()

    def _on_runner_done(self, rc: int) -> None:
        self.lbl_status.setText(f"執行結束 (Exit Code = {rc})")
        self.main_win.history_page.reload_report()

    def _sync_schedules(self) -> None:
        from PyQt5.QtWidgets import QInputDialog

        inspect_time, ok = QInputDialog.getText(
            self,
            "設定每日日誌巡檢時間",
            "各腳本維持原排程執行，請問每天幾點掃描今日日誌並發送 Discord 戰報？(24H HH:MM)",
            text="09:00",
        )
        if not ok or not inspect_time.strip():
            return

        py = sys.executable.replace("python.exe", "pythonw.exe")
        if not Path(py).is_file():
            py = sys.executable
        script = str(BASE_DIR / "orchestrator.py")
        args = f'"{script}" --profile morning --inspect'

        ps_cmd = (
            "$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest; "
            "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1); "
            f'$act = New-ScheduledTaskAction -Execute "{py}" -Argument \'{args}\' -WorkingDirectory "{BASE_DIR}"; '
            f'$trg = New-ScheduledTaskTrigger -Daily -At "{inspect_time.strip()}"; '
            'Register-ScheduledTask -TaskName "GachaOrchestrator_Inspect" -Action $act -Trigger $trg -Principal $principal -Settings $settings -Force | Out-Null'
        )
        res = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd], capture_output=True, text=True)
        if res.returncode == 0:
            InfoBar.success("巡檢排程已建立", f"每日 {inspect_time.strip()} 自動巡檢今日日誌並發送戰報（含開機補跑）", duration=5000, parent=self, position=InfoBarPosition.TOP)
        else:
            InfoBar.error("權限不足", "請對桌面捷徑按右鍵「以系統管理員身分執行」後再同步排程。", duration=6000, parent=self, position=InfoBarPosition.TOP)


class HistoryPage(QWidget):
    """Execution history, failure screenshot preview, and 1-click diagnostic bundle export."""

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
        tbox.addWidget(SubtitleLabel("執行紀錄與診斷匯出", self))
        tbox.addWidget(CaptionLabel("出問題時可直接匯出診斷包（自動排除 Webhook 密鑰），傳給開發者排查", self))
        top.addLayout(tbox)
        top.addStretch(1)
        self.btn_refresh = PushButton(FIF.SYNC, "重新整理", self)
        self.btn_export = PrimaryPushButton(FIF.SHARE, "匯出診斷日誌包 (.zip)", self)
        top.addWidget(self.btn_refresh)
        top.addWidget(self.btn_export)
        root.addLayout(top)

        self.lbl_summary = StrongBodyLabel("尚無執行紀錄", self)
        root.addWidget(self.lbl_summary)

        split = QHBoxLayout()
        self.txt_report = PlainTextEdit(self)
        self.txt_report.setReadOnly(True)
        split.addWidget(self.txt_report, 3)

        shot_card = CardWidget(self)
        slay = QVBoxLayout(shot_card)
        slay.addWidget(StrongBodyLabel("最近失敗現場截圖", self))
        self.lbl_shot = CaptionLabel("目前沒有失敗截圖", self)
        self.lbl_shot.setAlignment(Qt.AlignCenter)
        self.lbl_shot.setMinimumWidth(300)
        slay.addWidget(self.lbl_shot, 1)
        split.addWidget(shot_card, 2)
        root.addLayout(split, 1)

        self.btn_refresh.clicked.connect(self.reload_report)
        self.btn_export.clicked.connect(self._export_bundle)

    def reload_report(self) -> None:
        report_file = REPORTS_DIR / "daily_report.json"
        if not report_file.is_file():
            self.lbl_summary.setText("尚未執行過一條龍排程")
            self.txt_report.setPlainText("")
            return
        data = json.loads(report_file.read_text(encoding="utf-8"))
        self.lbl_summary.setText(
            f"上次時段：{data.get('profile')}｜{data.get('started_at_short')} ～ {data.get('finished_at_short')}｜"
            f"成功 {data.get('ok_count')}/{len(data.get('results', []))}"
        )
        lines = []
        latest_shot = None
        for r in data.get("results", []):
            lines.append(f"[{r['status']}] {r['name']} ({r.get('duration_sec', 0)}s, attempts={r.get('attempts', 1)})")
            if r.get("last_stage"):
                lines.append(f"  最後階段: {r['last_stage']}")
            for e in r.get("errors", []):
                lines.append(f"  錯誤: {e}")
            if r.get("screenshot") and Path(r["screenshot"]).is_file():
                latest_shot = r["screenshot"]
        self.txt_report.setPlainText("\n".join(lines))

        if latest_shot:
            pix = QPixmap(latest_shot).scaled(380, 260, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.lbl_shot.setPixmap(pix)
        else:
            self.lbl_shot.setText("最近一次執行無失敗截圖")

    def _export_bundle(self) -> None:
        zip_path = export_diagnostic_bundle()
        subprocess.Popen(["explorer", "/select,", str(zip_path)])
        InfoBar.success("匯出完成", f"已產生診斷包：{zip_path.name}（已開啟資料夾）", duration=5000, parent=self, position=InfoBarPosition.TOP)


class SettingsPage(QWidget):
    """Discord Webhook and general settings."""

    def __init__(self, main_win: "MainWindow") -> None:
        super().__init__(main_win)
        self.setObjectName("SettingsPage")
        self.main_win = main_win
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        root.addWidget(SubtitleLabel("通知與系統設定", self))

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
        ulay.addWidget(StrongBodyLabel(f"版本與自動更新（目前版本 v{get_local_version()}）", self))
        ulay.addWidget(CaptionLabel("從 GitHub 自動拉取最新程式碼與範本，個人 .env、tasks.json 與歷史紀錄會完整保留。", self))
        urow = QHBoxLayout()
        self.btn_check_update = PushButton(FIF.UPDATE, "檢查並更新", self)
        urow.addWidget(self.btn_check_update)
        urow.addStretch(1)
        ulay.addLayout(urow)
        root.addWidget(upd_card)
        root.addStretch(1)

        self.btn_save.clicked.connect(self._save_webhook)
        self.btn_test.clicked.connect(self._test_webhook)
        self.btn_check_update.clicked.connect(self._check_update)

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
        self.cfg.setdefault("schedules", {"morning": "05:05", "afternoon": "16:00"})

        self.setWindowTitle("GachaOrchestrator")
        self.resize(1060, 680)

        self.schedule_page = SchedulePage(self)
        self.history_page = HistoryPage(self)
        self.settings_page = SettingsPage(self)

        self.addSubInterface(self.schedule_page, FIF.CALENDAR, "排程總表")
        self.addSubInterface(self.history_page, FIF.HISTORY, "執行紀錄與匯出")
        self.addSubInterface(self.settings_page, FIF.SETTING, "通知設定", position=NavigationItemPosition.BOTTOM)

    def save_cfg(self) -> None:
        TASKS_PATH.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    from PyQt5.QtWidgets import QApplication

    setTheme(Theme.AUTO)
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())
