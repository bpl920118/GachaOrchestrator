# GachaOrchestrator — 完整架構、模組設計與實作文件 (Gemini Handoff)

> **專案倉庫**：`https://github.com/bpl920118/GachaOrchestrator`  
> **版本**：`v1.0.0`  
> **定位**：單機 Windows 串行調度器 + Win11 Fluent Design 可視化控制台（零背景常駐記憶體、單向 Discord Webhook 戰報推播、支援 Git/ZIP 自動更新）。

---

## 一、 核心設計原則（從痛點出發）

1. **單一互斥串行執行（取代分散固定時間表）**：
   - 使用 `msvcrt.locking` 檔案鎖確保同一時間只執行 1 款遊戲，前一款退出並清理殘留進程後才放行下一款。
   - 早班一條龍統一排在 `05:05`（避開 `04:00`/`05:00` 換日線差異），`March7th`（含差分宇宙週常）排在最後一棒給足 90 分鐘超時上限，徹底隔離失敗域；下午 `16:00` 單獨跑 `MAA` 二次清體。
2. **平時 0 MB 背景常駐**：
   - 不起常駐 Discord Bot；由 Windows 工作排程器（`Interactive` + `RunLevel Highest` + `StartWhenAvailable`）在排程時間喚醒 `orchestrator.py`，跑完發送 Discord Webhook 即退出。
3. **熱更新自癒（Auto-Heal）＋ 失敗前截圖**：
   - 支援 `process_exit`、`watch_process`、`log_sentinel` 三種結束判定模式。
   - 針對 `OK-WW` 等遇到熱更會拉著腳本一起關閉的情況：若未命中完成哨兵、跑不到 `min_valid_sec`（如 180 秒）、或命中更新關鍵字，等待 `retry_delay_sec`（如 60 秒）讓熱更套用完 → `taskkill /F /T` 清場 → 自動重試。
   - 真正失敗或超時時，在 `taskkill` 清場**之前**先以 `PIL.ImageGrab` 截圖並隨 Discord Webhook 一併送出。
4. **對非技術使用者極簡化**：
   - **Win11 原生 Fluent UI (`PyQt-Fluent-Widgets`)**：Master-Detail 單頁編輯，選 `.exe` 自動偵測 `ok-script` 家族 / `March7th` / `MAA` / `MaaEnd` 參數與 Log 路徑（`detect_task_template`）。
   - **一鍵匯出診斷包 (`.zip`)**：打包 `daily_report.json`、失敗截圖、`tasks.json` 與各遊戲最後 300 行日誌（**自動排除 `.env` 密鑰**）。
   - **自動更新 (`updater.py`)**：支援 `git pull --ff-only` 或 GitHub `main.zip` 覆蓋更新，嚴格保留 `.env`、`tasks.json` 與 `reports/`。

---

## 二、 專案目錄結構

```text
F:\GachaOrchestrator\
├── orchestrator.py           # 核心串行調度引擎（CLI + Mutex + Auto-Heal + 截圖）
├── gui.py                    # Win11 Fluent UI 控制台（24H 總表 + 智慧偵測 + 排程同步）
├── diagnostics.py            # 一鍵匯出診斷日誌包 (.zip)
├── updater.py                # GitHub 自動更新（Git / ZIP 雙模式，保留個人設定）
├── VERSION                   # 語意化版本號 (1.0.0)
├── 啟動控制台.bat             # 首次自動檢查安裝依賴並啟動 gui.py
├── adapters/                 # 可插拔日誌解析器
│   ├── __init__.py           # 解析器註冊表 (analyze_task_log)
│   ├── generic.py            # 萬用解析器（支援自訂 success_keywords / error_keywords）
│   ├── ok_script.py          # ok-nte / ok-ww / yes-bd2 / ok-sp 專用（過濾 INFO/DEBUG 誤報）
│   ├── march7th.py           # March7th Assistant 解析（抓取最後執行階段與關鍵 ERROR）
│   └── maa.py                # MAA / MaaEnd 解析（支援 log_sentinel 完成哨兵）
├── notifier/
│   └── discord_webhook.py    # 純 stdlib urllib multipart/form-data Webhook 推播（Embed + 截圖）
├── tasks.example.json        # 可分享設定範本
├── .env.example              # Webhook 環境變數範本
├── .gitignore                # 排除 .env、tasks.json、reports/、__pycache__/
└── README.md                 # 三步驟快速上手說明
```

---

## 三、 核心模組與數據流

### 1. 設定與安全邊界（`.env` + `tasks.json`）
- `.env` 僅存放 `DISCORD_WEBHOOK_URL=...`（不進 Git、不進診斷包）。
- `tasks.json` 定義 `schedules`（24H 時間對應表）、`profiles`（時段對應的任務 ID 陣列）與 `tasks`（各任務詳細指令、超時、重試、清理進程與 Log 路徑）。

### 2. 任務執行生命週期 (`orchestrator.py`)
1. `acquire_mutex()` 取得 `.orchestrator.lock` 非阻塞鎖，避免重複實例互搶視窗。
2. 依序執行 `profiles[profile]` 中 `enabled == True` 的任務：
   - `wait_for_task()` 依 `wait_mode` 監控進程或 Log 哨兵。
   - `analyze_task_log()` 讀取該次 `attempt_start` 之後更新的日誌，提取 `sentinel_matched`、`last_stage`、`errors`。
   - `should_retry()` 判斷是否觸發 Auto-Heal 重試（超時 / 非 0 退出 / 早退 / 命中重試關鍵字）。
   - 若最終失敗或超時：`capture_screenshot()` 先截圖 → `kill_processes()` 清理腳本與遊戲進程。
3. 寫出 `reports/daily_report.json`，並透過 `send_discord_webhook()` 發出單則彙整 Embed（含失敗截圖附件）。

### 3. Windows 排程設定規範
- 透過 PowerShell `Register-ScheduledTask` 建立 `GachaOrchestrator_morning` 與 `GachaOrchestrator_afternoon`：
  - `LogonType = Interactive`（避免 Session 0 黑畫面）
  - `RunLevel = Highest`（自動繼承管理員權限，免 UAC 彈窗）
  - `StartWhenAvailable = True`（電腦關機錯過時間，開機登入自動補跑）
  - 執行 `pythonw.exe orchestrator.py --profile <name>`（靜默不跳黑窗）。

---

## 四、 後續給 Gemini 接手擴充的方向參考

1. **打包單一 `.exe` 發行版（GitHub Releases）**：使用 PyInstaller / Nuitka 打包 `gui.py` + `orchestrator.py`，讓朋友連 Python 都不用裝，並讓 `updater.py` 對接 GitHub Releases。
2. **新增遊戲 Adapter**：在 `adapters/` 新增模組並在 `ADAPTERS` 註冊即可支援更多二遊工具；在 `gui.py` 的 `detect_task_template()` 補上對應特徵即可實現選 `.exe` 全自動填入。
3. **跨機 / 雙向互動擴充**：目前 `orchestrator.py` 已輸出結構化 `reports/daily_report.json`，未來若需升級為 Discord Bot 按鈕補跑，只需外掛一層 Bot 呼叫 `orchestrator.py --task <id>` 即可無痛升級。
