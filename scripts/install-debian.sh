#!/bin/sh
# URFilter 一键安装脚本（Debian 11+ / Ubuntu 22.04+，systemd）。
#
# 用法（在 VPS 上以 root 身份运行，项目目录里执行）：
#   sh scripts/install-debian.sh
#   TS_HOSTNAME=urfilter sh scripts/install-debian.sh        # 指定 Tailscale 设备名
#   TAILSCALE_AUTHKEY=tskey-auth-... sh scripts/install-debian.sh
#
# 做的事情：装 python3/venv、装 Tailscale（官方脚本）、建专用用户 urfilter、
# 拷代码到 /opt/urfilter、建 venv 装依赖、装 systemd 服务、配置
# tailscale serve（443，仅内网）和 tailscale funnel（8443，公网，仅 Agent 接口）、
# 设登录密码、启动服务。脚本可重复运行（已完成的步骤会自动跳过），更新代码
# 时解压新版本后再运行一次即可，账号、密码、令牌都会保留。
#
# 前提：Tailscale 后台 DNS 设置页已开启 MagicDNS 和 HTTPS 证书。
set -eu

SRC_DIR="${1:-$(pwd)}"
INSTALL_DIR=/opt/urfilter
DATA_DIR=/var/lib/urfilter
APP_USER=urfilter
PORT=18789
AGENT_PORT=18790
TS_HOSTNAME="${TS_HOSTNAME:-urfilter}"
DEFAULTS_FILE=/etc/default/urfilter

echo "== URFilter 安装（Debian / Ubuntu） =="
echo "源码目录：$SRC_DIR"
# 数据库已存在 = 这是更新（账号、密码、令牌都保留），结束时的提示不一样
IS_UPDATE=0
[ -f "$DATA_DIR/urfilter.db" ] && IS_UPDATE=1

# -- 1. 基本检查 --
if [ "$(id -u)" -ne 0 ]; then
    echo "错误：请用 root 身份运行本脚本（或 sudo sh scripts/install-debian.sh）。"
    exit 1
fi
if ! command -v systemctl >/dev/null 2>&1; then
    echo "错误：没有找到 systemctl。Alpine 请用 scripts/install-alpine.sh。"
    exit 1
fi
if [ ! -f "$SRC_DIR/app/main.py" ] || [ ! -f "$SRC_DIR/requirements-server.txt" ]; then
    echo "错误：源码目录里找不到 app/main.py 或 requirements-server.txt。"
    echo "请在项目目录里运行本脚本，或把项目目录当作第一个参数传入。"
    exit 1
fi
FREE_MB=$(df -m / | tail -n 1 | awk '{print $4}')
if [ "$FREE_MB" -lt 300 ]; then
    echo "错误：根分区剩余空间只有 ${FREE_MB}MB，至少需要 300MB。"
    exit 1
fi
echo "磁盘剩余 ${FREE_MB}MB。"

# -- 2. 系统包 --
export DEBIAN_FRONTEND=noninteractive
NEED_PKGS=""
command -v python3 >/dev/null 2>&1 || NEED_PKGS="$NEED_PKGS python3"
python3 -c 'import venv, ensurepip' >/dev/null 2>&1 || NEED_PKGS="$NEED_PKGS python3-venv"
command -v curl >/dev/null 2>&1 || NEED_PKGS="$NEED_PKGS curl"
[ -f /etc/ssl/certs/ca-certificates.crt ] || NEED_PKGS="$NEED_PKGS ca-certificates"
if [ -n "$NEED_PKGS" ]; then
    echo "安装系统包：$NEED_PKGS"
    apt-get update -q
    # shellcheck disable=SC2086
    apt-get install -y -q $NEED_PKGS
fi
# Ubuntu 上 python3-venv 有时要装带版本号的包（如 python3.12-venv）
if ! python3 -c 'import ensurepip' >/dev/null 2>&1; then
    PYVER=$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
    apt-get install -y -q "python${PYVER}-venv"
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    echo "错误：需要 Python 3.10 或更新版本，当前是 $(python3 -V 2>&1)。"
    echo "Debian 11 请先升级到 Debian 12，或换 Ubuntu 22.04 以上。"
    exit 1
fi
echo "Python：$(python3 -V 2>&1)"

# -- 3. Tailscale（官方安装脚本） --
if ! command -v tailscale >/dev/null 2>&1; then
    echo "安装 Tailscale（官方脚本 https://tailscale.com/install.sh）…"
    curl -fsSL https://tailscale.com/install.sh | sh
    echo ""
    echo "（上面 Tailscale 提示的 “tailscale up” 不用手动执行，本脚本稍后会自动处理。）"
    echo ""
fi
systemctl enable --now tailscaled >/dev/null 2>&1 || true
# 等 tailscaled 就绪（最多 10 秒），否则紧接着的 tailscale up 会报连不上后台服务。
i=0; while [ $i -lt 10 ] && ! tailscale status >/dev/null 2>&1 && ! tailscale status 2>&1 | grep -qi "logged out\|NeedsLogin"; do sleep 1; i=$((i+1)); done

# -- 4. 专用用户与数据目录 --
if ! id "$APP_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA_DIR" --no-create-home \
        --shell /usr/sbin/nologin --user-group "$APP_USER"
    echo "已创建用户 $APP_USER。"
fi
mkdir -p "$DATA_DIR"
chown "$APP_USER:$APP_USER" "$DATA_DIR"
chmod 0750 "$DATA_DIR"

# -- 5. 拷代码 --
mkdir -p "$INSTALL_DIR"
tar --exclude=./venv --exclude=./.venv --exclude=./data --exclude=__pycache__ \
    --exclude=.pytest_cache --exclude=./dist --exclude=./build --exclude=./.git \
    -cf - -C "$SRC_DIR" . | tar -xf - -C "$INSTALL_DIR"
chmod -R a+rX "$INSTALL_DIR"
echo "代码已复制到 $INSTALL_DIR。"

# -- 6. venv + 依赖（只用预编译轮子） --
if [ ! -x "$INSTALL_DIR/venv/bin/python" ]; then
    python3 -m venv "$INSTALL_DIR/venv"
fi
if ! "$INSTALL_DIR/venv/bin/pip" install -q --only-binary=:all: \
        -r "$INSTALL_DIR/requirements-server.txt"; then
    echo "官方 PyPI 安装失败，改用清华镜像重试…"
    "$INSTALL_DIR/venv/bin/pip" install -q --only-binary=:all: \
        --index-url https://pypi.tuna.tsinghua.edu.cn/simple \
        -r "$INSTALL_DIR/requirements-server.txt"
fi
"$INSTALL_DIR/venv/bin/python" -c "import fastapi, uvicorn, httpx, cryptography; print('依赖验证通过')"
chmod -R a+rX "$INSTALL_DIR/venv"

# -- 7. systemd 服务 --
cp "$INSTALL_DIR/init/urfilter.service" /etc/systemd/system/urfilter.service
install -m 0755 "$INSTALL_DIR/scripts/urfilter-cli.sh" /usr/local/bin/urfilter
[ -f "$DEFAULTS_FILE" ] || printf '# URFilter 环境变量（安装脚本生成）\n' > "$DEFAULTS_FILE"
systemctl daemon-reload
systemctl enable urfilter >/dev/null 2>&1
echo "systemd 服务已安装（开机自启）。"

# -- 8. Tailscale 登录 --
# --netfilter-mode=off --accept-dns=false：部分云厂商（如阿里云）的远程连接和
# 内网 DNS 在 100.64.0.0/10，Tailscale 默认防火墙规则会丢弃这些流量，导致 SSH
# 断开、域名解析失败。本工具只监听 127.0.0.1，关掉这两项不影响安全。
TS_UP_ARGS="--hostname=$TS_HOSTNAME --netfilter-mode=off --accept-dns=false"
if ! tailscale status --json 2>/dev/null | grep -q '"BackendState": *"Running"'; then
    if [ -n "${TAILSCALE_AUTHKEY:-}" ]; then
        # 去掉粘贴时带进来的空白，以及重复的前缀（tskey-auth-tskey-auth-...）
        TS_KEY=$(printf '%s' "$TAILSCALE_AUTHKEY" | tr -d ' \r\n\t' | sed 's/^\(tskey-auth-\)\{2,\}/tskey-auth-/')
        case "$TS_KEY" in
            tskey-api-*)
                echo "错误：这是 API 访问令牌（tskey-api-），不是授权密钥。"
                echo "请在 Tailscale 后台 Settings → Keys 点「Generate auth key」，用 tskey-auth- 开头的那个。"
                exit 1 ;;
            tskey-auth-*) ;;
            *)
                echo "错误：授权密钥格式不对，应该以 tskey-auth- 开头，长度 60 个字符以上。"
                exit 1 ;;
        esac
        echo "用授权密钥登录 Tailscale…"
        # shellcheck disable=SC2086
        tailscale up $TS_UP_ARGS --authkey="$TS_KEY"
    else
        echo ""
        echo "== 登录 Tailscale =="
        echo "下面会出现一个 https://login.tailscale.com/... 的链接："
        echo "用手机或电脑打开它，登录你的 Tailscale 账号并确认。确认后这里会自动继续。"
        echo "这个链接别发到公开场合：谁用它登录，这台 VPS 就会加入谁的 Tailscale。"
        echo "（会先出现一行 “Warning: netfilter=off” 的英文提示，是本脚本故意设置的，正常。）"
        echo ""
        # shellcheck disable=SC2086
        tailscale up $TS_UP_ARGS
    fi
fi
echo "Tailscale 已登录。"

# -- 9. tailscale serve：443（仅内网）-> 18789 完整网页 --
if tailscale serve status 2>/dev/null | grep -q "127.0.0.1:$PORT"; then
    echo "tailscale serve 已指向 $PORT，跳过。"
else
    tailscale serve --bg --https=443 "http://127.0.0.1:$PORT"
fi

# -- 10. 公开地址 --
DNS_NAME=$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
if [ -n "$DNS_NAME" ]; then
    PUBLIC_URL="https://$DNS_NAME"
    if grep -q "^URFILTER_PUBLIC_URL=" "$DEFAULTS_FILE"; then
        sed -i "s|^URFILTER_PUBLIC_URL=.*|URFILTER_PUBLIC_URL=$PUBLIC_URL|" "$DEFAULTS_FILE"
    else
        printf 'URFILTER_PUBLIC_URL=%s\n' "$PUBLIC_URL" >> "$DEFAULTS_FILE"
    fi
else
    PUBLIC_URL=""
    echo "警告：取不到 Tailscale DNS 名。请确认 Tailscale 后台已开启 MagicDNS。"
fi

# -- 11. tailscale funnel：8443（公网）-> 18790，只有 Agent 接口、订阅和手机页面 --
# Funnel 是按端口开的，不是按路径。443 上已挂完整网页，绝不能在 443 上开 funnel。
_funnel_443_on() {
    tailscale funnel status 2>/dev/null | grep -Eq "https://[^ :]+ \(Funnel on\)"
}
if _funnel_443_on; then
    echo "警告：检测到 443 上开了 funnel（会把登录页和 /api/ 公开），正在关闭…"
    # 不要用 tailscale funnel --https=443 off：它会把 443 上的内网网页一起删掉。
    tailscale serve --bg --https=443 "http://127.0.0.1:$PORT" 2>/dev/null || true
    if _funnel_443_on; then
        echo "错误：443 上的 funnel 未能关闭。请手动执行："
        echo "  tailscale serve --bg --https=443 http://127.0.0.1:$PORT"
        echo "确认 tailscale funnel status 里 443 不再是 Funnel on 后，再重新运行本脚本。"
        exit 1
    fi
fi
if tailscale funnel status 2>/dev/null | grep -q "127.0.0.1:$AGENT_PORT"; then
    echo "funnel 8443 已指向 $AGENT_PORT，跳过。"
elif echo "开启 funnel（第一次会显示一个链接，打开它在 Tailscale 后台点同意，这里会自动继续）…" \
        && tailscale funnel --bg --https=8443 "http://127.0.0.1:$AGENT_PORT"; then
    echo "funnel 已开启：8443 -> 127.0.0.1:$AGENT_PORT。"
else
    echo ""
    echo "警告：开启 funnel 失败。通常是 Tailscale 后台还没给这台机器开 Funnel 权限。"
    echo "请执行下面的命令，按它给出的链接在后台同意开启，然后重新运行本脚本："
    echo "  tailscale funnel --bg --https=8443 http://127.0.0.1:$AGENT_PORT"
fi

# -- 12. 配置文件模板 --
if [ ! -f "$DATA_DIR/urfilter.conf" ]; then
    cat > "$DATA_DIR/urfilter.conf" <<'EOF'
# URFilter 配置（KEY=VALUE，每行一个；# 开头为注释）。改完执行 systemctl restart urfilter。
# 账号数量上限（默认 3，最大 10）。URnetwork 官方表示可以扫描，但不建议使用太多账号。
# MAX_ACCOUNTS=3
# 推送服务（pushplus 或 serverchan；都空 = 不推送）：
# PUSH_SERVICE=
# PUSH_KEY=
# 允许跨域调用 /agent/* 的源。手机页面 /app/ 与接口同源，不需要填；
# 只有把页面托管在别的域名时才填（逗号分隔）：
# AGENT_CORS_ORIGINS=
# 每分钟限流次数（按来源 IP 计，默认 60）：
# AGENT_RATE_LIMIT_PER_MINUTE=60
EOF
fi
chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
chmod 0750 "$DATA_DIR"
chmod 0640 "$DATA_DIR/urfilter.conf"

# -- 13. 登录密码（交互式；已设置过则跳过） --
if [ -t 0 ]; then
    if ! su "$APP_USER" -s /bin/sh -c "cd '$INSTALL_DIR' && URFILTER_DATA_DIR='$DATA_DIR' '$INSTALL_DIR/venv/bin/python' -m app.main --set-password"; then
        echo "错误：设置登录密码失败。"
        exit 1
    fi
    chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
else
    echo "非交互运行，跳过密码设置：首次启动后用 journalctl -u urfilter 查看一次性设置链接。"
fi

# -- 14. 启动 --
systemctl restart urfilter
sleep 2
if ! systemctl is-active --quiet urfilter; then
    echo "错误：服务没有启动成功。查看原因：journalctl -u urfilter -n 50"
    exit 1
fi

echo ""
if [ "$IS_UPDATE" = 1 ]; then
    echo "================ 更新完成 ================"
    echo ""
    if [ -n "$PUBLIC_URL" ]; then echo "手机页面：$PUBLIC_URL:8443/app/（刷新一下就是新版）"; echo ""; fi
    su "$APP_USER" -s /bin/sh -c "cd '$INSTALL_DIR' && URFILTER_DATA_DIR='$DATA_DIR' venv/bin/python -m app.main --ensure-agent-token"
else
    echo "================ 安装完成 ================"
    echo ""
    if [ -n "$PUBLIC_URL" ]; then echo "手机页面：$PUBLIC_URL:8443/app/"; echo ""; fi
    su "$APP_USER" -s /bin/sh -c "cd '$INSTALL_DIR' && URFILTER_DATA_DIR='$DATA_DIR' venv/bin/python -m app.main --ensure-agent-token"
    echo "接下来（手机不用装 Tailscale）："
    echo "  1. 手机浏览器打开上面的手机页面，右上角「设置」里填令牌；"
    echo "  2. 点「添加账号」，填 URnetwork 授权码（https://ur.io/app/account/settings 生成）；"
    echo "  3. 选好国家和条件，点「开始筛选」。"
    echo ""
    if [ -n "$PUBLIC_URL" ]; then echo "管理网页（删除账号等，需要设备装 Tailscale 并登录同一账号）：$PUBLIC_URL"; fi
fi
echo ""
echo "管理命令：urfilter status 状态 | urfilter token 重新生成令牌 | urfilter update 更新"
echo "直接输入 urfilter 查看全部命令。"
