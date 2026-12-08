@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:8787"

echo [1/4] 通知控制台停止微信助手...
powershell -NoProfile -Command "try { $null = Invoke-RestMethod -Method Post -Uri '%URL%/api/worker/stop' -TimeoutSec 8 } catch {}"

echo [2/4] 关闭控制台与微信助手窗口...
taskkill /FI "WINDOWTITLE eq AI控制台*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq 微信助手*" /T /F >nul 2>&1

echo [3/4] 清理仍占用 8787 的进程...
powershell -NoProfile -Command "$pids=(Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue).OwningProcess; foreach($p in $pids){ if($p){ taskkill /PID $p /T /F *> $null } }"

echo [4/4] 检查结果...
powershell -NoProfile -Command "$c=Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue; if($c){ exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo 仍有进程占用 8787，请打开任务管理器结束对应的 python.exe。
) else (
  echo 已停止控制台与微信助手。
)
ping -n 4 127.0.0.1 >nul
