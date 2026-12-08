@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 微信自动化层依赖 rapidocr_onnxruntime，仅支持 Python 3.11/3.12。
rem 默认复用原项目 conda 环境；可用 set WECHAT_PYTHON=你的python路径 覆盖。
set "PY=D:\pycharm\condavenv\wechat_bot\python.exe"
if defined WECHAT_PYTHON set "PY=%WECHAT_PYTHON%"

if not exist "%PY%" (
  echo 未找到可用的 Python 3.11 环境: %PY%
  echo 请先创建环境并安装依赖:
  echo   conda create -n wechat_bot python=3.11 -y
  echo   conda activate wechat_bot
  echo   pip install -r vendor\wechat_bot\requirements.txt
  echo 然后设置 WECHAT_PYTHON 指向该解释器。
  pause
  exit /b 1
)

echo 使用解释器: %PY%
"%PY%" worker\main.py
pause
