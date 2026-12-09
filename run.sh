#!/bin/bash
# 源码运行（macOS / Linux）。pip 默认用清华源，失败时提示切换。
set -e
cd "$(dirname "$0")"
export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
export PIP_TRUSTED_HOST="${PIP_TRUSTED_HOST:-pypi.tuna.tsinghua.edu.cn}"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[错误] 未找到 python3，请先安装 Python 3.11 或更高版本。"
  exit 1
fi

if ! python3 -c "import fastapi, uvicorn, httpx, keyring, cryptography" 2>/dev/null; then
  echo "正在安装依赖（镜像：$PIP_INDEX_URL）..."
  if ! python3 -m pip install -r requirements.txt; then
    echo "[错误] pip 安装失败。可换其他镜像后重试，例如："
    echo "  PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/ PIP_TRUSTED_HOST=mirrors.aliyun.com ./run.sh"
    exit 1
  fi
fi

echo "启动 URnetwork 住宅 IP 自动筛选工具..."
echo "浏览器打开 http://127.0.0.1:18789/"
exec python3 -m app.main
