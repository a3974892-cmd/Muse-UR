#!/bin/bash
# 在 Windows 上构建 exe 用 build.bat；本脚本用于 macOS / Linux 构建同名可执行文件。
set -e
cd "$(dirname "$0")"
export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
export PIP_TRUSTED_HOST="${PIP_TRUSTED_HOST:-pypi.tuna.tsinghua.edu.cn}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 未找到 python3，请先安装 Python 3.11 或更高版本。"
  exit 1
fi

python3 -m pip install -r requirements.txt pyinstaller
python3 -m PyInstaller urfilter.spec --noconfirm
echo "打包完成：dist/URFilter"
