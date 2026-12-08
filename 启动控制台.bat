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
start "" http://127.0.0.1:8787
.\.venv\Scripts\python.exe backend\run.py
goto :eof

:error
echo.
echo 启动失败，请检查上面的错误信息。
pause
