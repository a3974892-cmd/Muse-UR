@echo off
chcp 65001 >nul
setlocal
cd /d %~dp0
set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
set PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn

where python >nul 2>&1
if errorlevel 1 (
  echo [错误] 未找到 Python，请先安装 Python 3.11 或更高版本。
  echo 下载地址：https://www.python.org/downloads/
  pause
  exit /b 1
)

python -c "import fastapi, uvicorn, httpx, keyring, cryptography" >nul 2>&1
if errorlevel 1 (
  echo 正在安装依赖（清华源）...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [错误] pip 安装失败。如果清华源不可用，可换其他镜像后重试，例如：
    echo   set PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
    echo   set PIP_TRUSTED_HOST=mirrors.aliyun.com
    echo   run.bat
    pause
    exit /b 1
  )
)

echo 启动 URnetwork 住宅 IP 自动筛选工具...
echo 浏览器打开 http://127.0.0.1:18789/
python -m app.main
pause
