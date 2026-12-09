#!/bin/sh
# URFilter 服务器部署一键安装脚本（Alpine Linux 3.21 / OpenRC / musl）。
#
# 用法（在 VPS 上以 root 身份运行）：
#   sh scripts/install-alpine.sh [项目源码目录，默认当前目录]
#   TAILSCALE_AUTHKEY=tskey-auth-... sh scripts/install-alpine.sh
#   SKIP_TAILSCALE_UP=1 sh scripts/install-alpine.sh   # 测试模式：跳过 tailscale up/serve
#
# 做的事情：建专用用户 urfilter、建 venv、装依赖（只用预编译轮子）、
# 拷代码到 /opt/urfilter、装 OpenRC 服务、起 tailscale、配 tailscale serve、
# 设登录密码、启动服务。脚本可重复运行（已完成的步骤会自动跳过）。
# 另外：配 Tailscale Funnel 只公开 8443 端口（指向本机 18790，只跑
# /agent/ 和 /s/ 的应用；登录页和 /api/ 仍只在内网可访问）。
# Funnel 是按端口开的，不是按路径：443 上 tailscale serve 已挂整站，
# 绝不能在 443 上开 funnel（会把登录页和 /api/ 全部公开到公网）。
# funnel 需要后台先开权限（见 README “Tailscale Funnel”一节），没开时这一步
# 只打警告不报错，之后按 README 开完权限再手动执行命令即可。
# 依赖 Tailscale 后台已开启 MagicDNS 和 HTTPS 证书（DNS 设置页）。
set -eu

SRC_DIR="${1:-$(pwd)}"
INSTALL_DIR=/opt/urfilter
DATA_DIR=/var/lib/urfilter
APP_USER=urfilter
PORT=18789
# 数据库已存在 = 这是更新（账号、密码、令牌都保留），结束时的提示不一样
IS_UPDATE=0
[ -f "$DATA_DIR/urfilter.db" ] && IS_UPDATE=1

echo "== URFilter 安装 =="
echo "源码目录：$SRC_DIR"
echo "安装目录：$INSTALL_DIR"
echo "数据目录：$DATA_DIR"

# -- 1. root 检查 --
if [ "$(id -u)" -ne 0 ]; then
    echo "错误：请用 root 身份运行本脚本。"
    exit 1
fi

# -- 2. 磁盘空间检查（至少 300MB） --
FREE_MB=$(df -m / | tail -n 1 | awk '{print $4}')
if [ "$FREE_MB" -lt 300 ]; then
    echo "错误：根分区剩余空间只有 ${FREE_MB}MB，至少需要 300MB。"
    exit 1
fi
echo "磁盘剩余 ${FREE_MB}MB，满足要求。"

# -- 3. 源码检查 --
if [ ! -f "$SRC_DIR/app/main.py" ] || [ ! -f "$SRC_DIR/requirements-server.txt" ]; then
    echo "错误：源码目录里找不到 app/main.py 或 requirements-server.txt。"
    echo "请在项目目录里运行本脚本，或把项目目录当作第一个参数传入。"
    exit 1
fi

# -- 4. 装系统包 --
# py3-pip 和 tailscale 在 community 仓库里；很多 VPS 镜像默认只开了 main，自动补上。
if ! grep -Eq '^[^#].*/community/?$' /etc/apk/repositories; then
    MAIN_LINE=$(grep -E '^[^#].*/main/?$' /etc/apk/repositories | head -n 1)
    if [ -n "$MAIN_LINE" ]; then
        echo "$MAIN_LINE" | sed 's#/main/*$#/community#' >> /etc/apk/repositories
        echo "已开启 community 软件源。"
        apk update >/dev/null 2>&1 || true
    fi
fi
if ! apk add --no-cache python3 py3-pip tailscale; then
    echo "错误：apk 安装失败。请确认 /etc/apk/repositories 里启用了 community"
    echo "仓库（tailscale 在 community 里），然后重新运行本脚本。"
    exit 1
fi

# -- 5. 专用用户 --
# 注意：BusyBox 的 adduser -S 不会自动建同名组（用户会进 nogroup 组），
# 而 chown urfilter:urfilter 和 command_user="urfilter:urfilter" 都需要这个组存在，
# 所以先建组。组检查独立于用户检查：之前某次失败重试时用户已在、组未建也能补上。
if ! grep -q "^$APP_USER:" /etc/group 2>/dev/null; then
    addgroup -S "$APP_USER"
fi
if ! id "$APP_USER" >/dev/null 2>&1; then
    adduser -S -D -H -h "$DATA_DIR" -s /sbin/nologin -G "$APP_USER" "$APP_USER"
    echo "已创建用户 $APP_USER。"
fi
mkdir -p "$DATA_DIR"
chown "$APP_USER:$APP_USER" "$DATA_DIR"
chmod 0750 "$DATA_DIR"

# -- 6. 拷代码 --
mkdir -p "$INSTALL_DIR"
tar --exclude=.venv --exclude=data --exclude=__pycache__ --exclude=.pytest_cache --exclude=dist \
    --exclude=build --exclude=.git -cf - -C "$SRC_DIR" . | tar -xf - -C "$INSTALL_DIR"
# 权限归一化：源码目录本身可能是 2770（宿主工作区默认），tar 会原样保留这个
# 模式，导致服务用户 urfilter 根本进不去安装目录、读不了代码，supervise-daemon
# 反复拉起失败且日志为空（容器实测确认）。安装目录里只有代码和 venv，没有
# 密钥（密钥在数据目录），所以直接给所有人读+执行权限，保证服务用户一定能跑。
chmod -R a+rX "$INSTALL_DIR"
echo "代码已复制到 $INSTALL_DIR。"

# -- 7. venv + 依赖（只用预编译轮子，绝不现场编译） --
if [ ! -x "$INSTALL_DIR/venv/bin/python" ]; then
    python3 -m venv "$INSTALL_DIR/venv"
fi
if ! "$INSTALL_DIR/venv/bin/pip" --version >/dev/null 2>&1; then
    "$INSTALL_DIR/venv/bin/python" -m ensurepip --default-pip
fi
if ! "$INSTALL_DIR/venv/bin/pip" install --only-binary=:all: \
        --index-url https://pypi.tuna.tsinghua.edu.cn/simple \
        -r "$INSTALL_DIR/requirements-server.txt"; then
    echo "清华源安装失败，改用默认 PyPI 重试…"
    "$INSTALL_DIR/venv/bin/pip" install --only-binary=:all: \
        -r "$INSTALL_DIR/requirements-server.txt"
fi
"$INSTALL_DIR/venv/bin/python" -c "import fastapi, uvicorn, httpx, cryptography; print('依赖验证通过：', cryptography.__version__)"
echo "依赖安装完成。"

# -- 8. OpenRC 服务 + 日志文件 --
cp "$INSTALL_DIR/init/urfilter" /etc/init.d/urfilter
chmod +x /etc/init.d/urfilter
mkdir -p /usr/local/bin
cp "$INSTALL_DIR/scripts/urfilter-cli.sh" /usr/local/bin/urfilter
chmod 0755 /usr/local/bin/urfilter
if [ ! -f /etc/conf.d/urfilter ]; then
    printf '# URFilter 配置（安装脚本生成）\nURFILTER_DATA_DIR=%s\n' "$DATA_DIR" > /etc/conf.d/urfilter
fi
# 日志文件属主 urfilter:urfilter、0640：服务能写，其他用户读不到里面的一次性设置链接。
touch /var/log/urfilter.log
chown urfilter:urfilter /var/log/urfilter.log
chmod 0640 /var/log/urfilter.log
rc-update add urfilter default >/dev/null 2>&1 || true
rc-update add tailscale default >/dev/null 2>&1 || true
echo "OpenRC 服务已安装（开机自启）。"

# -- 9. tailscale + 登录 --
# 测试模式（SKIP_TAILSCALE_UP=1）：跳过 tailscale up 和 tailscale serve，
# 仅用于容器里验证安装流程；正常部署不要设这个变量。
if [ -n "${SKIP_TAILSCALE_UP:-}" ]; then
    echo "测试模式（SKIP_TAILSCALE_UP=1）：跳过 tailscale up 和 tailscale serve。"
    PUBLIC_URL=""
else
rc-service tailscale start >/dev/null 2>&1 || rc-service tailscale restart >/dev/null 2>&1 || true
# 等 tailscaled 就绪（最多 10 秒），否则紧接着的 tailscale up 会报连不上后台服务。
i=0; while [ $i -lt 10 ] && ! tailscale status >/dev/null 2>&1 && ! tailscale status 2>&1 | grep -qi "logged out\|NeedsLogin"; do sleep 1; i=$((i+1)); done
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
        # --netfilter-mode=off --accept-dns=false：见 README。阿里云 Workbench
        # 和内网 DNS 在 100.64.0.0/10，Tailscale 默认防火墙会丢弃这些流量，
        # 导致 SSH 断开；不接管 DNS，避免内网域名解析被改道。
        tailscale up --hostname="${TS_HOSTNAME:-urfilter}" --netfilter-mode=off --accept-dns=false --authkey="$TS_KEY"
    else
        echo ""
        echo "== 登录 Tailscale =="
        echo "下面会出现一个 https://login.tailscale.com/... 的链接："
        echo "用手机或电脑打开它，登录你的 Tailscale 账号并确认。确认后这里会自动继续。"
        echo "这个链接别发到公开场合：谁用它登录，这台 VPS 就会加入谁的 Tailscale。"
        echo "（会先出现一行 “Warning: netfilter=off” 的英文提示，是本脚本故意设置的，正常。）"
        echo ""
        # --netfilter-mode=off --accept-dns=false 不能省：部分云厂商（如阿里云）的
        # 远程连接和内网 DNS 在 100.64.0.0/10，缺了它 SSH 可能断开。
        tailscale up --hostname="${TS_HOSTNAME:-urfilter}" --netfilter-mode=off --accept-dns=false
    fi
fi
echo "Tailscale 已登录。"

# -- 10. tailscale serve：HTTPS 代理到本地 18789 --
if tailscale serve status 2>/dev/null | grep -q "$PORT"; then
    echo "tailscale serve 已在服务 $PORT，跳过。"
else
    tailscale serve --bg "$PORT"
    echo "tailscale serve 已配置：https://<机器名>.<tailnet>.ts.net -> 127.0.0.1:$PORT"
fi

# -- 11. 公开地址写入配置 --
DNS_NAME=$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
if [ -n "$DNS_NAME" ]; then
    PUBLIC_URL="https://$DNS_NAME"
    if grep -q "^URFILTER_PUBLIC_URL=" /etc/conf.d/urfilter 2>/dev/null; then
        sed -i "s|^URFILTER_PUBLIC_URL=.*|URFILTER_PUBLIC_URL=$PUBLIC_URL|" /etc/conf.d/urfilter
    else
        printf 'URFILTER_PUBLIC_URL=%s\n' "$PUBLIC_URL" >> /etc/conf.d/urfilter
    fi
    echo "公开地址：$PUBLIC_URL"
else
    echo "警告：取不到 Tailscale DNS 名，订阅地址将用 127.0.0.1 生成。"
    echo "请检查 tailscaled 是否正常，或手动把 URFILTER_PUBLIC_URL 写进 /etc/conf.d/urfilter。"
    PUBLIC_URL=""
fi

# -- 11b. Tailscale Funnel：8443 -> 本机 18790（仅 /agent/* + /s/*） --
# 关键：Funnel 是按端口开的，不是按路径。443 上 tailscale serve 已挂整站，
# 绝不能在 443 上开 funnel；所以 funnel 只走 8443，指向只注册 /agent/*
# 和 /s/* 的 18790 端口。先检查 443 上是否误开过 funnel，有就关掉。
# funnel status 的输出形如：
#   https://my-vps.example-tailnet.ts.net (Funnel on)        <- 443（无端口）
#   https://my-vps.example-tailnet.ts.net:8443 (Funnel on)   <- 8443（带端口）
# 所以“443 已开”的判断是：URL 里没有 :端口、后面跟 (Funnel on)。
AGENT_PORT=18790
_funnel_443_on() {
    tailscale funnel status 2>/dev/null | grep -Eq "https://[^ :]+ \(Funnel on\)"
}
if _funnel_443_on; then
    echo "警告：检测到 443 上已开 funnel（会把登录页和 /api/ 公开），正在关闭…"
    # 注意：不要用 `tailscale funnel --https=443 off`，它会把 443 上的 serve
    # 挂载（内网整站）一起删掉。重新执行 serve 挂载同一端口：serve 会把该
    # 端口的 funnel 关掉，同时保留挂载。
    tailscale serve --bg --https=443 "http://127.0.0.1:$PORT" 2>/dev/null || true
    if _funnel_443_on; then
        echo "错误：443 上的 funnel 未能关闭，请手动执行 tailscale serve --bg --https=443 http://127.0.0.1:18789"
        echo "后再重新运行本脚本（不要继续部署，登录页不能暴露到公网）。"
        exit 1
    fi
    echo "443 上的 funnel 已关闭。"
fi
if tailscale funnel status 2>/dev/null | grep -q "127.0.0.1:$AGENT_PORT"; then
    echo "funnel 已在公开 8443 -> 127.0.0.1:$AGENT_PORT，跳过。"
elif echo "开启 funnel（第一次会显示一个链接，打开它在 Tailscale 后台点同意，这里会自动继续）…" \
        && tailscale funnel --bg --https=8443 "http://127.0.0.1:$AGENT_PORT"; then
    echo "funnel 已公开 8443 -> 127.0.0.1:$AGENT_PORT。"
else
    echo "警告：funnel 公开 8443 失败（可能后台还没开 funnel 权限）。"
    echo "按 README “Tailscale Funnel”一节开完权限后手动执行："
    echo "  tailscale funnel --bg --https=8443 http://127.0.0.1:18790"
fi
fi

# -- 12. 登录密码（交互式；已有密码时跳过） --
if [ -t 0 ]; then
    echo ""
    echo "下面设置登录密码（至少 8 位）："
    # 必须先 cd 到安装目录再以 urfilter 用户执行：从 /root 下运行时
    # urfilter 用户读不到当前目录，python -m app.main 会找不到模块。
    if ! su "$APP_USER" -s /bin/sh -c "cd \"$INSTALL_DIR\" && URFILTER_DATA_DIR=$DATA_DIR \"$INSTALL_DIR/venv/bin/python\" -m app.main --set-password"; then
        echo "错误：设置登录密码失败。请确认 $INSTALL_DIR 的权限和内容无误，然后重新运行本脚本。"
        exit 1
    fi
else
    echo "非交互运行，跳过密码设置：首次启动时服务日志会打一次性设置链接。"
fi

# -- 12b. 数据目录归属兜底 --
# 密码文件 urfilter.db 和应用日志都在数据目录里，必须属于服务用户。如果管理
# 员曾经以 root 身份直接跑过 --set-password（而不是经 su urfilter），
# urfilter.db 会变成 root 所有，服务启动时报 sqlite3 unable to open database
# file 且服务日志为空（容器实测确认）。启动前统一改回，避免这种静默失败。
chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
chmod 0750 "$DATA_DIR"

# -- 12c. Agent 配置文件模板（urfilter.conf） --
# Agent 接口（/agent/*）和推送的配置：CORS 允许的源、推送服务。文件不存在时
# 服务按默认跑（不允许任何跨域、不推送）。含推送密钥，所以只给 urfilter 用户读。
if [ ! -f "$DATA_DIR/urfilter.conf" ]; then
    cat > "$DATA_DIR/urfilter.conf" <<'EOF'
# URFilter Agent 配置（KEY=VALUE，每行一个；# 开头为注释）。
# 环境变量优先于这里的配置；改完要重启服务（rc-service urfilter restart）。
# 允许跨域调用 /agent/* 的源（逗号分隔，填空间的域名；留空 = 不允许任何跨域）：
# AGENT_CORS_ORIGINS=https://<空间域名>
# 每分钟限流次数（按来源 IP 计，默认 60）：
# AGENT_RATE_LIMIT_PER_MINUTE=60
# 推送服务（pushplus 或 serverchan；都空 = 不推送）：
# PUSH_SERVICE=
# PUSH_KEY=
# 订阅地址用 https://<主机名>:8443/s/<id>（funnel 8443 -> 18790），
# 内网页面上显示的也是这个地址，手机 FlClash 不开 Tailscale 也能更新。
EOF
    chown "$APP_USER:$APP_USER" "$DATA_DIR/urfilter.conf"
    chmod 0640 "$DATA_DIR/urfilter.conf"
    echo "已生成 Agent 配置模板 $DATA_DIR/urfilter.conf（按需填写后重启服务）。"
fi

# -- 13. 启动服务 --
if rc-service urfilter status >/dev/null 2>&1; then
    rc-service urfilter restart
else
    rc-service urfilter start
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
