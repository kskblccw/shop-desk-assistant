@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:8787"

rem ── 1. 控制台已在运行：不重复启动后端 ────────────────────────────────────────
powershell -NoProfile -Command "$c=Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue; if($c){ exit 0 } else { exit 1 }"
if not errorlevel 1 (
  echo 控制台已在运行，直接打开 %URL%
  start "" "%URL%"
  goto :start_worker
)

rem ── 2. 启动后端控制台，并等待健康检查通过 ────────────────────────────────────
rem 让「启动控制台」不要自己开浏览器，否则会先弹出一个打不开的空白页
set "ATTENDANT_NO_BROWSER=1"
start "AI控制台" cmd /k "%~dp0启动控制台.bat"
echo 正在等待控制台就绪...
powershell -NoProfile -Command "$ok=$false; for($i=0; $i -lt 40; $i++){ try { $r=Invoke-RestMethod -Uri '%URL%/api/health' -TimeoutSec 2; if($r.ok){ $ok=$true; break } } catch {}; Start-Sleep -Milliseconds 800 }; if($ok){ exit 0 } else { exit 1 }"
if errorlevel 1 (
  echo.
  echo 控制台启动超时，请查看「AI控制台」窗口里的报错信息。
  pause
  exit /b 1
)
start "" "%URL%"

:start_worker
rem ── 3. 微信助手已在线则跳过，避免重复启动 ────────────────────────────────────
powershell -NoProfile -Command "try { $s=Invoke-RestMethod -Uri '%URL%/api/status' -TimeoutSec 3; if($s.worker.online){ exit 0 } else { exit 1 } } catch { exit 1 }"
if not errorlevel 1 (
  echo 微信助手已在运行，无需重复启动。
  exit /b 0
)

start "微信助手" cmd /k "%~dp0启动微信助手.bat"
exit /b 0
