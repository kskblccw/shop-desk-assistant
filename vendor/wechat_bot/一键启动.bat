@echo off
setlocal
cd /d "%~dp0"

set "PYW=D:\pycharm\condavenv\wechat_bot\pythonw.exe"

if not exist "%PYW%" (
    echo [错误] 未找到 Python 环境：%PYW%
    echo 请确认 conda 环境 wechat_bot 是否存在，或修改本脚本开头的 PYW 路径。
    pause
    exit /b 1
)

rem ---- 1. 启动控制中心 GUI，已运行则跳过 ----
powershell -NoProfile -Command "if (-not (Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'wechat_bot_gui_dev\.py' })) { Start-Process -FilePath '%PYW%' -ArgumentList 'wechat_bot_gui_dev.py' }"

rem ---- 2. 启动后台自动回复守护，已运行则跳过 ----
set "BOT_RUNNING="
if exist wechat_bot_dev.pid (
    for /f "usebackq delims=" %%i in ("wechat_bot_dev.pid") do (
        tasklist /fi "PID eq %%i" 2>nul | find "%%i" >nul && set "BOT_RUNNING=1"
    )
)
if not defined BOT_RUNNING (
    start "" "%PYW%" "wechat_ai_bot_dev.py"
    echo 后台守护进程已启动。
) else (
    echo 后台守护进程已在运行，跳过启动。
)

echo.
echo 启动完成：控制中心 + 后台自动回复守护
echo 当前为「前台常驻模式」：请让微信窗口保持在前台，否则消息只会入队等待补发。
echo 日志文件：%~dp0wechat_bot_dev.log
powershell -NoProfile -Command "Start-Sleep -Seconds 3"
