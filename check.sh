#!/bin/sh
# URFilter VPS 检测：这台 VPS 适不适合装 URFilter。只读，不安装、不修改任何东西。
#
# 有几台 VPS 就分别跑一次，比较最后一行的评分：
#   sh -c "$(curl -fsSL https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/check.sh)"
#   sh -c "$(wget -qO- https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/check.sh)"
#
# 安装脚本会先用 --gate 模式跑一遍：有硬伤（装不上）就停止安装。
# 退出码：0 = 可以装；1 = 有硬伤，不能装。

GATE=0
[ "${1:-}" = "--gate" ] && GATE=1

SCORE=100
FATAL=""
WARN=""
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

fatal() { FATAL="${FATAL}  ✗ $1
"; }
warn()  { WARN="${WARN}  ! $1
"; }
minus() { SCORE=$((SCORE - $1)); }
have()  { command -v "$1" >/dev/null 2>&1; }
# 浮点比较：gt 1.5 1.2 → 真
gt() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a > b) }'; }

# http_probe URL → 打印 "状态码 秒数"（失败时状态码为 000）
http_probe() {
    if have curl; then
        curl -s -o /dev/null -m 15 -A "$UA" -w "%{http_code} %{time_total}" "$1" 2>/dev/null || echo "000 15"
    elif have wget; then
        s=$(date +%s)
        if wget -q -T 15 -U "$UA" -O /dev/null "$1" 2>/dev/null; then echo "200 $(( $(date +%s) - s ))"; else echo "000 15"; fi
    else
        echo "000 0"
    fi
}
ok_code() { case "$1" in 2*|3*) return 0 ;; *) return 1 ;; esac; }

# tcp_ms 主机 端口 → 打印建立 TCP 连接的毫秒数，失败打印空
tcp_ms() {
    have curl || return 0
    # 连上后 2 秒超时退出；time_connect 记录的是 TCP 建连耗时，连不上时为 0
    t=$(curl -s -o /dev/null --connect-timeout 5 -m 2 -w "%{time_connect}" "telnet://$1:$2" </dev/null 2>/dev/null)
    awk -v t="${t:-0}" 'BEGIN { if (t + 0 > 0) printf "%d", t * 1000 }'
}

line() { printf '%s\n' "------------------------------------------------------------"; }

echo ""
echo "== URFilter VPS 检测（只读，不会修改系统） =="
line

# ---------- 1. 系统 ----------
OS_ID=""; OS_VER=""; OS_NAME="未知"
if [ -f /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    OS_ID="${ID:-}"; OS_VER="${VERSION_ID:-}"; OS_NAME="${PRETTY_NAME:-$ID}"
fi
ARCH=$(uname -m 2>/dev/null || echo "?")
echo "系统：$OS_NAME（$ARCH）"
case "$OS_ID" in
    alpine)
        major=$(echo "$OS_VER" | cut -d. -f1); minor=$(echo "$OS_VER" | cut -d. -f2)
        if [ "${major:-0}" -lt 3 ] || { [ "${major:-0}" -eq 3 ] && [ "${minor:-0}" -lt 19 ]; }; then
            fatal "Alpine 版本太旧（需要 3.19 以上）"
        fi ;;
    debian)
        [ "${OS_VER%%.*}" -ge 11 ] 2>/dev/null || fatal "Debian 版本太旧（需要 11 以上）" ;;
    ubuntu)
        [ "${OS_VER%%.*}" -ge 22 ] 2>/dev/null || fatal "Ubuntu 版本太旧（需要 22.04 以上）" ;;
    *)
        fatal "暂不支持这个系统（支持 Debian 11+ / Ubuntu 22.04+ / Alpine 3.19+）" ;;
esac
case "$ARCH" in
    x86_64|amd64|aarch64|arm64) ;;
    *) fatal "不支持 $ARCH 架构（依赖只有 x86_64 / aarch64 的预编译包）" ;;
esac
if [ ! -c /dev/net/tun ]; then
    warn "没有 /dev/net/tun（常见于 OpenVZ/LXC）：Tailscale 可能要用用户态模式，建议换 KVM 机型"
    minus 15
fi

# ---------- 2. 资源 ----------
MEM_MB=$(awk '/MemTotal/ { printf "%d", $2 / 1024 }' /proc/meminfo 2>/dev/null)
DISK_MB=$(df -m / 2>/dev/null | awk 'NR==2 { print $4 }')
echo "内存：${MEM_MB:-?} MB    硬盘剩余：${DISK_MB:-?} MB"
if [ -n "$DISK_MB" ] && [ "$DISK_MB" -lt 300 ]; then
    fatal "硬盘剩余 ${DISK_MB} MB，至少需要 300 MB"
elif [ -n "$DISK_MB" ] && [ "$DISK_MB" -lt 600 ]; then
    warn "硬盘剩余不多（${DISK_MB} MB），能装，但要留意日志和系统更新"
    minus 5
fi
if [ -n "$MEM_MB" ] && [ "$MEM_MB" -lt 256 ]; then
    warn "内存只有 ${MEM_MB} MB，程序约占 60–100 MB，可能吃紧"
    minus 10
fi

# ---------- 3. 位置 ----------
LOC=""
if have curl; then LOC=$(curl -s -m 8 "http://ip-api.com/line/?fields=countryCode,country,regionName,city,isp" 2>/dev/null)
elif have wget; then LOC=$(wget -qO- -T 8 "http://ip-api.com/line/?fields=countryCode,country,regionName,city,isp" 2>/dev/null); fi
CC=$(echo "$LOC" | sed -n 1p)
if [ -n "$CC" ]; then
    echo "位置：$(echo "$LOC" | sed -n 2p) $(echo "$LOC" | sed -n 3p) $(echo "$LOC" | sed -n 4p)（$(echo "$LOC" | sed -n 5p)）"
else
    echo "位置：查询失败"
fi
if [ "$CC" = "CN" ]; then
    warn "中国大陆 VPS：连 URnetwork、GitHub、Tailscale 都可能不稳定，不推荐"
    minus 40
fi

# ---------- 4. 连通性 ----------
line
echo "网站连通（状态码 / 耗时）："
probe() {  # probe 名称 URL 必需(1/0) 慢阈值秒
    r=$(http_probe "$2"); code=${r%% *}; tm=${r##* }
    if ok_code "$code"; then
        printf "  ✓ %-22s %s  %ss\n" "$1" "$code" "$tm"
        if gt "$tm" "$4"; then warn "$1 较慢（${tm}s）"; minus 5; fi
        return 0
    fi
    printf "  ✗ %-22s 连不上\n" "$1"
    if [ "$3" = 1 ]; then fatal "连不上 $1"; else warn "连不上 $1"; minus 5; fi
    return 1
}
UR_T=""
r=$(http_probe "https://api.bringyour.com/network/provider-locations"); code=${r%% *}; UR_T=${r##* }
if ok_code "$code"; then
    printf "  ✓ %-22s %s  %ss\n" "URnetwork 接口" "$code" "$UR_T"
    if gt "$UR_T" 3; then minus 25; warn "URnetwork 接口很慢（${UR_T}s）"
    elif gt "$UR_T" 1.5; then minus 10; fi
else
    printf "  ✗ %-22s 连不上\n" "URnetwork 接口"
    fatal "连不上 URnetwork 接口（api.bringyour.com），这台 VPS 没法用"
    UR_T=""
fi
probe "GitHub（下载代码）"   "https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/check.sh" 1 5
probe "Tailscale 登录服务"   "https://controlplane.tailscale.com/key?v=71" 1 3
if [ "$OS_ID" = "alpine" ]; then
    probe "Alpine 软件源"    "https://dl-cdn.alpinelinux.org/alpine/" 1 5
else
    probe "Tailscale 软件源" "https://pkgs.tailscale.com/" 1 5
fi
if ! probe "PyPI（装依赖）" "https://pypi.org/simple/fastapi/" 0 5; then
    probe "清华 PyPI 镜像" "https://pypi.tuna.tsinghua.edu.cn/simple/fastapi/" 1 5 >/dev/null || true
fi
probe "ip-api（检测网站）"     "http://ip-api.com/json/8.8.8.8" 0 3
probe "Scamalytics（检测网站）" "https://scamalytics.com/ip/8.8.8.8" 0 5

# ---------- 5. 到 URnetwork 代理节点的连接速度 ----------
line
echo "到 URnetwork 代理节点（TCP 连接耗时，越小越好）："
SUM=0; N=0
for h in by-us-fmt-5-edge-3 by-us-fmt-5-edge-4 by-us-fmt-5-edge-7; do
    ms=$(tcp_ms "$h.bringyour.com" 7154)
    if [ -n "$ms" ]; then
        printf "  ✓ %-22s %s ms\n" "$h" "$ms"; SUM=$((SUM + ms)); N=$((N + 1))
    else
        printf "  - %-22s 未测到\n" "$h"
    fi
done
EDGE_AVG=""
if [ "$N" -gt 0 ]; then
    EDGE_AVG=$((SUM / N))
    if   [ "$EDGE_AVG" -lt 150 ]; then :
    elif [ "$EDGE_AVG" -lt 300 ]; then minus 5
    elif [ "$EDGE_AVG" -lt 500 ]; then minus 15
    else minus 25; warn "到代理节点很慢（平均 ${EDGE_AVG} ms），筛选时延迟会偏大"; fi
else
    echo "  （没有 curl 或节点名称已变化，跳过这一项）"
fi

# ---------- 6. 已有环境 ----------
if have tailscale; then
    if tailscale status --json 2>/dev/null | grep -q '"BackendState": *"Running"'; then
        echo ""
        echo "Tailscale：已安装并已登录"
    fi
fi
if [ -d /opt/urfilter ]; then echo "URFilter：已安装（再运行安装命令就是更新）"; fi

# ---------- 结论 ----------
[ "$SCORE" -lt 0 ] && SCORE=0
line
if [ -n "$FATAL" ]; then
    echo "不能安装，原因："
    printf '%s' "$FATAL"
fi
if [ -n "$WARN" ]; then
    echo "需要注意："
    printf '%s' "$WARN"
fi
if [ -n "$FATAL" ]; then
    VERDICT="不能用"
elif [ "$SCORE" -ge 80 ]; then
    VERDICT="很合适"
elif [ "$SCORE" -ge 60 ]; then
    VERDICT="能用"
else
    VERDICT="勉强能用，有更好的就换"
fi
SUMMARY="评分 ${SCORE}/100（${VERDICT}）"
[ -n "$CC" ] && SUMMARY="$SUMMARY  位置 $CC"
[ -n "$UR_T" ] && SUMMARY="$SUMMARY  UR接口 ${UR_T}s"
[ -n "$EDGE_AVG" ] && SUMMARY="$SUMMARY  代理节点 ${EDGE_AVG}ms"
[ -n "$DISK_MB" ] && SUMMARY="$SUMMARY  硬盘 ${DISK_MB}MB"
echo ""
echo "$SUMMARY"
echo "有多台 VPS 就都跑一次，选评分最高的；评分接近时选离你近的，测出的延迟更有参考价值。"
echo ""

if [ -n "$FATAL" ]; then exit 1; fi
exit 0
