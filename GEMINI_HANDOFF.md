# GachaOrchestrator v2.1.0 — 架構、代碼與設計文件 (Gemini Handoff)

> **專案倉庫**：`https://github.com/bpl920118/GachaOrchestrator`  
> **版本**：`v2.1.0`  
> **核心定位**：**不介入正常啟動**（各腳本維持原排程與 UAC 機制）；`GachaOrchestrator` 專責 **今日日誌巡檢＋失敗時透過原 Windows 排程串行補跑＋Discord Webhook 戰報推播＋一鍵診斷包匯出**。

---

## 一、 核心運作流程（`v2.1.0`）

```text
[清晨各腳本維持原排程各自執行]
   ├── 04:05 March7th (星穹鐵道)
   ├── 06:05 OK-NTE (異環)
   ├── 06:35 MaaEnd (終末地)
   ├── 06:55 MAA (明日方舟)
   ├── 07:30 OK-WW (鳴潮)
   └── 08:00 yes-bd2 (棕塵 2)
         │
         ▼ (每日 09:00 由 GachaOrchestrator_Inspect 喚醒)
[orchestrator.py]
   ├── 1. inspect_task()：掃描各腳本今日最新 Log，判定 OK / WARN_ERRORS / INCOMPLETE / MISSING_LOG
   ├── 2. 若 auto_rerun_on_fail=true 且狀態異常：
   │      └── rerun_via_windows_scheduler()：
   │            清理殘留遊戲進程 → 呼叫 schtasks /Run /TN <原排程名> (繼承原 Admin/NoUAC)
   │            → 串行等待完成哨兵或超時 → 重新解析 Log (HEALED / WARN_ERRORS / FAILED)
   └── 3. send_discord_webhook()：將最終結構化戰報（含最後階段與錯誤內容）發至 Discord
```

---

## 二、 專案目錄與模組職責

```text
F:\GachaOrchestrator\
├── orchestrator.py           # 日誌巡檢與原排程串行補跑引擎
├── gui.py                    # Win11 Fluent UI 控制台 (PyQt5 + PyQt-Fluent-Widgets)
├── diagnostics.py            # 一鍵匯出診斷日誌包 (.zip，自動排除 .env 密鑰)
├── updater.py                # GitHub 自動更新（Git pull / ZIP 覆蓋雙模式）
├── VERSION                   # 2.1.0
├── 啟動控制台.bat             # 首次自動檢查安裝依賴並啟動 gui.py
├── adapters/                 # 可插拔日誌解析器
│   ├── __init__.py           # ADAPTERS 註冊表
│   ├── generic.py            # 萬用解析器 (可自訂 success_keywords / error_keywords)
│   ├── ok_script.py          # ok-nte / ok-ww / yes-bd2 / ok-sp 解析（過濾 INFO/DEBUG 誤報）
│   ├── march7th.py           # March7th Assistant 解析（抓取最後階段與關鍵 ERROR）
│   └── maa.py                # MAA / MaaEnd 解析
├── notifier/
│   └── discord_webhook.py    # 純 stdlib urllib Webhook 推播 (Embed + 附件)
├── tasks.example.json        # 可分享設定範本
├── .env.example              # Webhook 環境變數範本
├── .gitignore                # 排除 .env、tasks.json、reports/、__pycache__/
└── README.md                 # 三步驟快速上手說明
```

---

## 三、 UI 與使用者防呆設計 (`gui.py`)

1. **選資料夾自動識別 (`detect_monitor_template`)**：選擇腳本根目錄即自動辨識 `ok-script` 家族、`March7th`、`MAA`、`MaaEnd` 並帶入 `log_glob` 與 `adapter`。
2. **抓取系統排程時間 (`_pull_windows_times`)**：透過 `Get-ScheduledTask` 自動讀回各工具在 Windows 排程器裡的實際啟動時間與 `windows_task_name`。
3. **無痛診斷與更新**：一鍵產生不含 `.env` 的 `debug_bundle_*.zip` 供開發者排錯，並內建一鍵檢查/套用 GitHub 更新。
