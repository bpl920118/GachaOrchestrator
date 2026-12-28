@echo off
cd /d "%~dp0"
python -c "import qfluentwidgets, psutil, PIL" 2>nul
if errorlevel 1 (
    echo 首次啟動：正在安裝介面與工具依賴，請稍候...
    pip install psutil pillow PyQt-Fluent-Widgets
)
start "" pythonw "%~dp0gui.py"
