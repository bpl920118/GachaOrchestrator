# GachaOrchestrator v2.0.0 — 純日誌監控與通知架構文件 (Gemini Handoff)

> **專案倉庫**：`https://github.com/bpl920118/GachaOrchestrator`  
> **版本**：`v2.0.0`  
> **核心定位**：**不介入任何遊戲啟動與進程控制**。各家二遊腳本維持各自原本的排程與 UAC 機制；`GachaOrchestrator` 專心擔任「純日誌巡檢監督員＋Discord Webhook 戰報推播＋一鍵診斷包匯出」。

---

## 一、 設計轉折與核心原則

1. **為何不接管啟動？**
   - 各腳本（`March7th`、`ok-nte`、`ok-ww`、`yes-bd2`、`MAA`、`MaaEnd`）本身已有成熟的 UAC 權限、熱更重啟與排程機制；由外部程式強行拉起反而容易遇到 UAC 彈窗或誤殺更新。
2. **純日誌監控（平時 0 MB 駐留，無需管理員權限）**：
   - `orchestrator.py` 僅在每日指定時間（預設 `09:00`）由 Windows 工作排程器喚醒一次（`RunLevel Limited`，不需 UAC），讀取各家今日最新的 Log，彙整狀態、最後進行階段與關鍵錯誤，透過 Discord Webhook 發送單則結構化戰報後立即退出。
3. **極簡 Win11 Fluent UI (`gui.py`)**：
   - 支援「選資料夾自動識別 Log 路徑與解析器（`detect_monitor_template`）」以及「從 Windows 工作排程器自動抓取各腳本啟動時間（`抓取系統排程時間`）」。
   - 支援 **一鍵匯出診斷日誌包 (`.zip`)**（自動排除 `.env` 密鑰）。
   - 支援 **GitHub 自動更新 (`updater.py`)**（保留 `.env`、`tasks.json` 與 `reports/`）。

---

## 二、 專案目錄結構

```text
F:\GachaOrchestrator\
├── orchestrator.py           # 純日誌巡檢引擎（掃描今日 Log + 發送 Discord Webhook）
├── gui.py                    # Win11 Fluent UI 控制台（日誌監控 / 巡檢紀錄與匯出 / 通知與更新）
├── diagnostics.py            # 一鍵匯出診斷日誌包 (.zip)
├── updater.py                # GitHub 自動更新（Git / ZIP 雙模式）
├── VERSION                   # 2.0.0
├── 啟動控制台.bat             # 首次自動檢查安裝依賴並啟動 gui.py
├── adapters/                 # 可插拔日誌解析器 (generic / ok_script / march7th / maa)
├── notifier/
│   └── discord_webhook.py    # 純 stdlib urllib Webhook 推播
├── tasks.example.json        # 可分享設定範本
├── .env.example              # Webhook 環境變數範本
├── .gitignore                # 排除 .env、tasks.json、reports/、__pycache__/
└── README.md                 # 快速上手說明
```
