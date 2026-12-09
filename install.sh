#!/bin/sh
# URFilter 一键安装 / 更新入口。
#
# 在 VPS 上以 root 身份执行（二选一，看系统里有 curl 还是 wget）：
#   sh -c "$(curl -fsSL https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/install.sh)"
#   sh -c "$(wget -qO- https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/install.sh)"
#
# 它会：下载最新代码 → 检测这台 VPS 并打分（不合适可以按 n 退出，系统不会有改动）
# → 识别系统（Alpine / Debian / Ubuntu）运行对应的安装脚本。
# 安装过程中只需要做三件事：打开 Tailscale 登录链接确认、（第一次）在 Tailscale
# 后台同意开启 HTTPS 证书和 Funnel、设置一个管理网页的登录密码。
# 更新代码时再执行一次同样的命令即可，账号、密码、令牌都会保留。
#
# 可选环境变量：
#   TS_HOSTNAME=urfilter      Tailscale 里的设备名（会出现在网址里，别用真名）
#   URFILTER_REF=main         安装哪个分支或标签（如 v1.0.0）
set -eu

REPO="${URFILTER_REPO:-a3974892-cmd/Muse-UR}"
REF="${URFILTER_REF:-main}"

if [ "$(id -u)" -ne 0 ]; then
    echo "请用 root 身份运行（先执行 sudo -i 或 su -）。"
    exit 1
fi
fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$2" "$1"
    else
        echo "系统里没有 curl 也没有 wget，先安装其中一个。"
        exit 1
    fi
}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM

echo "下载 URFilter（$REPO@$REF）…"
case "$REF" in
    v[0-9]*) URL="https://codeload.github.com/$REPO/tar.gz/refs/tags/$REF" ;;
    *)       URL="https://codeload.github.com/$REPO/tar.gz/refs/heads/$REF" ;;
esac
fetch "$URL" "$TMP/src.tar.gz"
tar -xzf "$TMP/src.tar.gz" -C "$TMP"
SRC=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n 1)
if [ -z "$SRC" ] || [ ! -f "$SRC/app/main.py" ]; then
    echo "下载的代码不完整，请稍后重试。"
    exit 1
fi

cd "$SRC"

# 先检测这台 VPS：有硬伤（硬盘不够、连不上 URnetwork/GitHub/Tailscale、系统不支持）就不装。
# 想跳过检测：SKIP_CHECK=1
if [ -z "${SKIP_CHECK:-}" ] && [ -f "$SRC/check.sh" ]; then
    if ! sh "$SRC/check.sh" --gate; then
        echo "这台 VPS 检测没通过，已停止安装，系统没有任何改动。"
        exit 1
    fi
    # 有终端时问一句：手上有几台 VPS 的人，可以先在每台上看评分，再挑一台装。
    if [ -t 0 ] && [ -z "${YES:-}" ]; then
        if [ -d /opt/urfilter ]; then
            printf "检测通过。这台已经装过，继续就是更新。继续吗？[Y/n] "
        else
            echo "有好几台 VPS 的话，可以先按 n 退出，在其他 VPS 上执行同一条命令比较评分，再挑一台装。"
            printf "在这台 VPS 上安装吗？[Y/n] "
        fi
        read -r ANSWER || ANSWER=""
        case "$ANSWER" in
            n|N|no|NO) echo "已退出，系统没有任何改动。"; exit 0 ;;
        esac
    fi
    echo "开始安装…"
    echo ""
fi

if [ -f /etc/alpine-release ]; then
    sh scripts/install-alpine.sh "$SRC"
elif command -v apt-get >/dev/null 2>&1 && command -v systemctl >/dev/null 2>&1; then
    sh scripts/install-debian.sh "$SRC"
else
    echo "暂时只支持 Alpine、Debian、Ubuntu。当前系统："
    cat /etc/os-release 2>/dev/null | head -n 2 || true
    exit 1
fi
