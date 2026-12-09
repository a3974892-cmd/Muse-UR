#!/bin/sh
# urfilter 管理命令（安装脚本会复制到 /usr/local/bin/urfilter）。用 root 执行。
APP=/opt/urfilter
DATA=/var/lib/urfilter
REPO_RAW=https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main

usage() {
    cat <<'EOF'
用法：urfilter <命令>

  urfilter status                 查看运行状态和对外开放情况
  urfilter logs                   查看最近的日志
  urfilter restart                重启服务
  urfilter token                  重新生成手机页面令牌（旧令牌立即失效）
  urfilter password               重设管理网页密码
  urfilter allow-origin <地址>    允许某个网页（如 Muse 空间）调用接口，并重启服务
  urfilter update                 更新到最新版（账号、密码、令牌都会保留）
EOF
}

need_root() {
    if [ "$(id -u)" -ne 0 ]; then echo "请用 root 执行（先 sudo -i）。"; exit 1; fi
}

# 以 urfilter 用户运行程序的维护命令（参数都经过程序自身校验）
run_app() {
    su urfilter -s /bin/sh -c "cd '$APP' && URFILTER_DATA_DIR='$DATA' venv/bin/python -m app.main $*"
}

is_systemd() { [ -f /etc/systemd/system/urfilter.service ] && command -v systemctl >/dev/null 2>&1; }

svc_restart() {
    if is_systemd; then systemctl restart urfilter; else rc-service urfilter restart; fi
}

case "${1:-}" in
    status)
        need_root
        if is_systemd; then systemctl --no-pager status urfilter | head -n 5; else rc-service urfilter status; fi
        echo ""
        echo "对外开放（只应有 :8443 是 Funnel on，不带端口的必须是 tailnet only）："
        tailscale funnel status 2>/dev/null || echo "  tailscale 未运行"
        ;;
    logs)
        need_root
        if is_systemd; then journalctl -u urfilter -n 100 --no-pager; else tail -n 100 /var/log/urfilter.log; fi
        ;;
    restart)
        need_root; svc_restart; echo "已重启。"
        ;;
    token)
        need_root; run_app --create-agent-token
        ;;
    password)
        need_root; run_app --set-password --force
        ;;
    allow-origin)
        need_root
        if [ -z "${2:-}" ]; then echo "用法：urfilter allow-origin https://xxxx.metaaivm.com"; exit 1; fi
        # 只允许 origin 里会出现的字符，避免被当成 shell 命令解释
        case "$2" in *[!A-Za-z0-9.:/_-]*) echo "地址格式不对：要以 https:// 开头，例如 https://xxxx.metaaivm.com"; exit 1 ;; esac
        run_app --allow-origin "$2" && svc_restart && echo "已重启，现在可以在这个网页里连接 VPS 了。"
        ;;
    update)
        need_root
        if command -v curl >/dev/null 2>&1; then sh -c "$(curl -fsSL "$REPO_RAW/install.sh")"
        else sh -c "$(wget -qO- "$REPO_RAW/install.sh")"; fi
        ;;
    *)
        usage
        ;;
esac
