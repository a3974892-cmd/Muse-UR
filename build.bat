@echo off
chcp 65001 >nul
setlocal
cd /d %~dp0
set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
set PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn

where python >nul 2>&1
if errorlevel 1 (
  echo [错误] 未找到 Python，请先安装 Python 3.11 或更高版本。
  pause
  exit /b 1
)

echo 正在安装依赖（清华源）...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo [错误] pip 安装失败。可换镜像后重试，例如：
  echo   set PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
  echo   set PIP_TRUSTED_HOST=mirrors.aliyun.com
  echo   build.bat
  pause
  exit /b 1
)

python -m pip install pyinstaller
if errorlevel 1 (
  echo [错误] PyInstaller 安装失败。
  pause
  exit /b 1
)

echo 正在打包单个 exe（可能需要几分钟）...
python -m PyInstaller urfilter.spec --noconfirm
if errorlevel 1 (
  echo [错误] 打包失败。
  pause
  exit /b 1
)

echo.
echo 打包完成：dist\URFilter.exe
echo 双击即可运行，不依赖本机 Python。
pause
