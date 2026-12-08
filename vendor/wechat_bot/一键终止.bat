@echo off
setlocal
cd /d "%~dp0"

set "PY=D:\pycharm\condavenv\wechat_bot\python.exe"

rem ---- 1. 优雅关闭控制中心（触发其退出逻辑，自动把离屏的微信拉回桌面） ----
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'wechat_bot_gui_dev\.py' } | ForEach-Object { $p = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue; if ($p) { $p.CloseMainWindow() | Out-Null } }"

rem ---- 2. 等待控制中心自行退出 ----
powershell -NoProfile -Command "Start-Sleep -Seconds 3"

rem ---- 3. 停止后台守护进程 ----
if exist "%PY%" (
    "%PY%" kill_wechat_bot_dev.py
) else (
    echo [提示] 未找到 Python 环境，改用进程匹配方式结束。
)

rem ---- 4. 兜底清理所有残留进程 ----
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'wechat_ai_bot_dev\.py|wechat_bot_gui_dev\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
del /q wechat_bot_dev.pid 2>nul

echo.
echo 已全部停止：控制中心 + 后台守护
pause
