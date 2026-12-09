"""全局配置：端口、数据目录、随机接口密钥、Host 校验、常量。

两种模式：
- 本地模式（默认）：只监听 127.0.0.1:18789，接口用启动时生成的随机密钥。
- 服务器模式（--server）：仍只监听 127.0.0.1:18789，对外通过
  tailscale serve 走 https://<机器名>.<tailnet>.ts.net 访问；登录用
  密码 + 会话 Cookie。
"""
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

HOST = "127.0.0.1"
PORT = 18789

# 只跑 /agent/* 与 /s/* 的第二监听端口（服务器模式）。
# Funnel 是按端口开的，不是按路径：443 上 tailscale serve 已挂整站，
# 绝不能在 443 上开 funnel；所以另起 18790，只注册 /agent/* 和 /s/*，
# 再由 funnel 从 8443 指向它。18789 维持原样，只给内网 tailscale serve 用。
AGENT_PORT = 18790
# Funnel 对外端口：443 留给 tailscale serve（内网整站），funnel 只走 8443。
FUNNEL_PORT = 8443

SERVER_MODE = False

# 启动时生成一次的随机接口密钥（仅本地模式用），注入前端页面供 JS 调用。
API_TOKEN = secrets.token_urlsafe(32)

# 数据目录：Windows 用 %LOCALAPPDATA%\URFilter，其余系统用 ~/.local/share/urfilter。
# 可用环境变量 URFILTER_DATA_DIR 或 --data-dir 覆盖（便于测试与服务器部署）。
if os.environ.get("URFILTER_DATA_DIR"):
    DATA_DIR = Path(os.environ["URFILTER_DATA_DIR"])
elif sys.platform.startswith("win"):
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "URFilter"
else:
    DATA_DIR = Path.home() / ".local" / "share" / "urfilter"

DB_PATH = DATA_DIR / "urfilter.db"
CONFIG_PATH = DATA_DIR / "config.json"
SECRET_FILE = DATA_DIR / "secrets.enc"
MASTER_KEY_PATH = DATA_DIR / "master.key"

# 公开访问地址（服务器模式）：优先环境变量 URFILTER_PUBLIC_URL 或
# --public-url，如 https://vps.tailnet.ts.net；其次启动时尝试从
# tailscale status 取 DNS 名；取不到则回退 http://127.0.0.1:18789。
PUBLIC_URL = os.environ.get("URFILTER_PUBLIC_URL", "").rstrip("/")

# 会话与登录锁定（服务器模式）。
SESSION_TTL_SECONDS = 7 * 24 * 3600
SESSION_COOKIE_NAME = "urf_session"
PASSWORD_MIN_LENGTH = 8
PASSWORD_ITERATIONS = 600_000
LOCKOUT_MAX_ATTEMPTS = 5
LOCKOUT_WINDOW_SECONDS = 15 * 60
SETUP_TOKEN_TTL_SECONDS = 15 * 60

# Agent 接口（/agent/*，供浏览器里的静态空间调用）配置。
# 来源优先级：环境变量 > 数据目录下的 urfilter.conf（KEY=VALUE，每行一个）
# > 默认值。load_server_config() 在 main 启动时读一次。
AGENT_CORS_ORIGINS = os.environ.get("AGENT_CORS_ORIGINS", "")
PUSH_SERVICE = os.environ.get("PUSH_SERVICE", "")
PUSH_KEY = os.environ.get("PUSH_KEY", "")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


AGENT_RATE_LIMIT_PER_MINUTE = _env_int("AGENT_RATE_LIMIT_PER_MINUTE", 60)

# 账号数量上限。URnetwork 官方表示可以用工具扫描，但不建议使用太多账号，
# 所以默认最多 3 个；确有需要可在 urfilter.conf 里调整（1–10）。
MAX_ACCOUNTS_DEFAULT = 3
MAX_ACCOUNTS_HARD_LIMIT = 10
MAX_ACCOUNTS = max(1, min(_env_int("MAX_ACCOUNTS", MAX_ACCOUNTS_DEFAULT), MAX_ACCOUNTS_HARD_LIMIT))
# 每个 URnetwork 账号每天最多尝试多少次（北京时间 0 点重置）。0 = 不限制。
# VPS 自用默认不限制；体验版（共享出口 IP）建议设 50，避免大量请求从同一批 IP 发往 URnetwork。
DAILY_ATTEMPT_LIMIT = max(0, _env_int("DAILY_ATTEMPT_LIMIT", 0))
MULTI_ACCOUNT_NOTICE = (
    "URnetwork 官方表示可以用工具扫描，但不建议使用太多账号。"
    "多个免费账号叠加使用可能被视为绕过免费额度，请适度使用。"
)

# 环境变量里已设置过的键（urfilter.conf 不覆盖它们）。
_ENV_SET = {
    name for name in ("AGENT_CORS_ORIGINS", "AGENT_RATE_LIMIT_PER_MINUTE",
                      "PUSH_SERVICE", "PUSH_KEY", "MAX_ACCOUNTS", "DAILY_ATTEMPT_LIMIT")
    if os.environ.get(name)
}

# urfilter.conf 的文件名（放在数据目录下）。
AGENT_CONFIG_FILENAME = "urfilter.conf"


def load_server_config():
    """读数据目录下的 urfilter.conf（KEY=VALUE，每行一个，# 开头为注释）。

    只填环境变量里没有的项；环境变量优先。文件不存在时静默跳过。
    在 main 启动时调用一次。"""
    global AGENT_CORS_ORIGINS, AGENT_RATE_LIMIT_PER_MINUTE, PUSH_SERVICE, PUSH_KEY, MAX_ACCOUNTS
    global DAILY_ATTEMPT_LIMIT
    conf_path = DATA_DIR / AGENT_CONFIG_FILENAME
    try:
        text = conf_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key in _ENV_SET:
            continue
        if key == "AGENT_CORS_ORIGINS":
            AGENT_CORS_ORIGINS = value
        elif key == "AGENT_RATE_LIMIT_PER_MINUTE":
            try:
                AGENT_RATE_LIMIT_PER_MINUTE = max(1, int(value))
            except ValueError:
                pass
        elif key == "PUSH_SERVICE":
            PUSH_SERVICE = value.lower()
        elif key == "PUSH_KEY":
            PUSH_KEY = value
        elif key == "MAX_ACCOUNTS":
            try:
                MAX_ACCOUNTS = max(1, min(int(value), MAX_ACCOUNTS_HARD_LIMIT))
            except ValueError:
                pass
        elif key == "DAILY_ATTEMPT_LIMIT":
            try:
                DAILY_ATTEMPT_LIMIT = max(0, int(value))
            except ValueError:
                pass


_ORIGIN_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$")


def normalize_origin(value: str) -> str:
    """把用户粘贴的地址整理成 origin：去掉空白、路径和结尾斜杠；只接受 https。"""
    v = (value or "").strip()
    if re.search(r"\s", v):
        raise ValueError("地址里有空格或换行，请重新复制")
    m = re.match(r"^(https://[^/?#]+)", v)
    if m:
        v = m.group(1)
    v = v.rstrip("/").lower()
    if not _ORIGIN_RE.match(v):
        raise ValueError("地址格式不对：要以 https:// 开头，例如 https://xxxx.metaaivm.com")
    return v


def add_cors_origin(value: str) -> list:
    """把 origin 加进数据目录的 urfilter.conf（AGENT_CORS_ORIGINS，逗号分隔，去重）。
    返回写入后的全部 origin。其他配置行原样保留。"""
    origin = normalize_origin(value)
    ensure_data_dir()
    path = DATA_DIR / AGENT_CONFIG_FILENAME
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    current = []
    kept = []
    for line in lines:
        s = line.strip()
        if s.startswith("AGENT_CORS_ORIGINS="):
            current += [o.strip() for o in s.partition("=")[2].strip().strip('"').strip("'").split(",") if o.strip()]
            continue
        kept.append(line)
    if origin not in current:
        current.append(origin)
    kept.append("AGENT_CORS_ORIGINS=" + ",".join(current))
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    try:
        path.chmod(0o640)
    except OSError:
        pass
    return current


def agent_cors_origins():
    """Agent 接口允许的跨域源列表（精确匹配 Origin 头；空 = 不允许任何跨域）。"""
    return [o.strip() for o in (AGENT_CORS_ORIGINS or "").split(",") if o.strip()]

# 检测网站用的浏览器 User-Agent（Scamalytics、ping0 这类网页不带会被拦）。
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# 已知机房 IP：命中即直接淘汰，不再查检测网站。
KNOWN_DATACENTER_IPS = {
    "23.246.184.30",
    "23.246.184.33",
}

# 出口首测默认超时（秒）。
EXIT_PROBE_TIMEOUT = 8

# ip-api 免费版速率：45 次/分钟，留余量按 40 次/分钟控速。
IPAPI_PER_MINUTE = 40


def apply_overrides(data_dir=None, port=None, server_mode=None, public_url=None):
    """main.py 启动时应用命令行参数（要在建 Store 之前调用）。"""
    global DATA_DIR, DB_PATH, CONFIG_PATH, SECRET_FILE, MASTER_KEY_PATH
    global PORT, SERVER_MODE, PUBLIC_URL
    if data_dir:
        DATA_DIR = Path(data_dir)
        DB_PATH = DATA_DIR / "urfilter.db"
        CONFIG_PATH = DATA_DIR / "config.json"
        SECRET_FILE = DATA_DIR / "secrets.enc"
        MASTER_KEY_PATH = DATA_DIR / "master.key"
    if port:
        PORT = int(port)
    if server_mode is not None:
        SERVER_MODE = bool(server_mode)
    if public_url:
        PUBLIC_URL = public_url.rstrip("/")


def ensure_data_dir() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def _hostname_of(host_header: str) -> str:
    """从 Host 头里取主机名（去掉端口；兼容 [::1]:18789 这种写法）。"""
    h = (host_header or "").strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else ""
    return h.split(":")[0]


def _public_hostname():
    if not PUBLIC_URL:
        return None
    try:
        return urlparse(PUBLIC_URL).hostname
    except Exception:
        return None


def is_allowed_host(host_header: str) -> bool:
    """Host 校验（防 DNS rebinding）：只接受本地回环地址，以及服务器模式下
    配置的公开地址主机名。Tailscale DNS 名也接受（funnel 的 Host 头就是它；
    启动时 tailscale 未就绪时这里做一次带缓存的兜底查询）。"""
    hostname = _hostname_of(host_header)
    if hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    if SERVER_MODE:
        public = _public_hostname()
        if public and hostname == public:
            return True
        dns = _cached_tailscale_dns_name()
        if dns and hostname == dns:
            return True
    return False


_TS_DNS_CACHE = {"tried": False, "name": None}


def _cached_tailscale_dns_name():
    """本机 Tailscale DNS 名（进程内只查一次；失败记 None，不再重试）。"""
    if not _TS_DNS_CACHE["tried"]:
        _TS_DNS_CACHE["tried"] = True
        _TS_DNS_CACHE["name"] = _tailscale_dns_name()
    return _TS_DNS_CACHE["name"]


def _tailscale_dns_name():
    """从 tailscale status 取本机的 DNS 名（ts.net 主机名），失败返回 None。
    只在服务器模式启动时调用一次；urfilter 用户可能没有权限读 tailscaled，
    失败是正常的（以 URFILTER_PUBLIC_URL 为准）。"""
    try:
        out = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode != 0:
            return None
        dns = (json.loads(out.stdout).get("Self") or {}).get("DNSName", "")
        return dns.rstrip(".") or None
    except Exception:
        return None


def resolve_public_url() -> str:
    """确定订阅地址用的公开基地址（服务器模式启动时调用一次）。

    优先 URFILTER_PUBLIC_URL / --public-url；其次 tailscale status 的 DNS 名
    （https://<机器名>.<tailnet>.ts.net）；取不到则回退 127.0.0.1。"""
    global PUBLIC_URL
    if PUBLIC_URL:
        return PUBLIC_URL
    if SERVER_MODE:
        dns = _tailscale_dns_name()
        if dns:
            PUBLIC_URL = f"https://{dns}"
    return PUBLIC_URL or f"http://127.0.0.1:{PORT}"


def public_base_url() -> str:
    """订阅地址用的公开基地址（main 启动时已解析过；未解析时回退本地地址）。"""
    return PUBLIC_URL or f"http://127.0.0.1:{PORT}"


def subscription_base_url() -> str:
    """订阅地址用的公开基地址：https://<主机名>:8443（Funnel 端口）。

    主机名优先 URFILTER_PUBLIC_URL 的 host（去掉端口），其次 tailscale
    status 的 DNS 名；取不到则回退 http://127.0.0.1:<AGENT_PORT>。
    订阅走 8443 funnel → 18790，不经过 443 的内网站，所以这里不用
    public_base_url()（那是 443 内网站的地址）。"""
    host = _public_hostname()
    if not host and SERVER_MODE:
        host = _tailscale_dns_name()
    if host:
        return f"https://{host}:{FUNNEL_PORT}"
    return f"http://127.0.0.1:{AGENT_PORT}"
