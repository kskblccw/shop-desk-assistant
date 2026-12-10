@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 首次运行，创建 Python 虚拟环境并安装后端依赖...
  python -m venv .venv
  if errorlevel 1 goto :error
  .\.venv\Scripts\python.exe -m pip install --upgrade pip -q
  .\.venv\Scripts\pip.exe install -r requirements.txt -q
  if errorlevel 1 goto :error
)

if not exist "frontend\dist\index.html" (
  echo [2/3] 构建前端控制台...
  pushd frontend
  if not exist node_modules call npm install --no-audit --no-fund
  call npm run build
  popd
  if errorlevel 1 goto :error
)

echo [3/3] 启动 AI 控制台: http://127.0.0.1:8787
rem 由「一键启动」调用时不在这里开页面，它会在健康检查通过后自己打开，避免重复弹两个页面
if defined ATTENDANT_NO_BROWSER goto :run
rem 等端口真正可访问后再打开浏览器，否则先弹出的页面会显示「无法访问此网站」
start "" /b powershell -NoProfile -Command "for($i=0; $i -lt 60; $i++){ try { $r=Invoke-RestMethod -Uri 'http://127.0.0.1:8787/api/health' -TimeoutSec 2; if($r.ok){ break } } catch {}; Start-Sleep -Milliseconds 800 }; Start-Process 'http://127.0.0.1:8787'"

:run
.\.venv\Scripts\python.exe backend\run.py
goto :eof

:error
echo.
echo 启动失败，请检查上面的错误信息。
pause
