"""五个检测网站的调用与解析。

- ip-api.com：基础，必选，最先查。hosting=true 即机房。
- IPPure：经该代理访问，返回请求者自己的信息（?ip= 参数无效）。
- Scamalytics：HTML，正则取 Fraud Score 和标记为 Yes 的项。
- proxycheck.io：JSON，取 proxy/type/risk。
- ping0.cc：HTML，经常返回验证码，检测到就标“未知”并跳过。
任何网站查询失败都只跳过该项，不判失败。
Scamalytics、ping0 这类网页请求带正常浏览器 User-Agent，否则容易被拦。
"""
import json
import re

import httpx

from . import config
from .probe import ProbeError, https_get_via_proxy

BROWSER_HEADERS = {
    "User-Agent": config.BROWSER_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Scamalytics 黑名单项：命中任意一项即黑名单不干净。
SCAMALYTICS_BLACKLIST = {"Firehol", "IP2ProxyLite", "IPsum", "Spamhaus", "X4Bnet"}

# ping0 / Scamalytics 出现人机验证时的特征文本。
CAPTCHA_MARKERS = ("captcha", "turnstile", "阿里云", "aliyun", "verify you are human",
                   "please verify", "challenge-platform")

DETECTORS = [
    {
        "id": "ipapi",
        "name": "ip-api.com",
        "required": True,
        "supports": {"residential": True, "native": False, "blacklist": False,
                     "proxy": True, "fraud": False},
        "note": "基础检测，必选，最先查。",
    },
    {
        "id": "ippure",
        "name": "IPPure",
        "required": False,
        "supports": {"residential": True, "native": True, "blacklist": False,
                     "proxy": False, "fraud": True},
        "note": "推荐。经代理访问，返回请求者自己的信息。",
    },
    {
        "id": "scamalytics",
        "name": "Scamalytics",
        "required": False,
        "supports": {"residential": False, "native": False, "blacklist": True,
                     "proxy": True, "fraud": True},
        "note": "推荐。解析 Fraud Score 与黑名单命中。",
    },
    {
        "id": "proxycheck",
        "name": "proxycheck.io",
        "required": False,
        "supports": {"residential": True, "native": False, "blacklist": False,
                     "proxy": True, "fraud": True},
        "note": "可选。免 key 每天约 100 次。",
    },
    {
        "id": "ping0",
        "name": "ping0.cc",
        "required": False,
        "supports": {"residential": True, "native": True, "blacklist": False,
                     "proxy": False, "fraud": True},
        "note": "可选。经常返回验证码，遇到验证码标未知并跳过。",
    },
]

_FRAUD_SCORE_RE = re.compile(r"Fraud Score:\s*(\d+)", re.IGNORECASE)
_RISK_YES_RE = re.compile(
    r"<th>([^<]+)</th>\s*<td><div class=\"risk yes\">", re.IGNORECASE
)


def check_ipapi(ip: str, timeout: float = 10.0) -> dict:
    """ip-api：免费 45 次/分钟。"""
    fields = "status,countryCode,regionName,city,isp,org,as,hosting,proxy,mobile"
    url = f"http://ip-api.com/json/{ip}?fields={fields}"
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url)
        data = resp.json()
    except Exception as exc:
        return {"status": "error", "error": str(exc)}
    if data.get("status") != "success":
        return {"status": "error", "error": data.get("message", "ip-api 查询失败")}
    return {
        "status": "ok",
        "country_code": data.get("countryCode"),
        "region": data.get("regionName"),
        "city": data.get("city"),
        "isp": data.get("isp"),
        "org": data.get("org"),
        "asn": data.get("as"),
        "hosting": bool(data.get("hosting")),
        "proxy": bool(data.get("proxy")),
        "mobile": bool(data.get("mobile")),
    }


def check_ippure_via_proxy(proxy_host: str, proxy_port: int, token: str,
                           timeout: float = 10.0) -> dict:
    """IPPure：经代理访问，核对返回的 ip 等于出口 IP。"""
    try:
        status, body, _elapsed = https_get_via_proxy(
            proxy_host, proxy_port, token, "my.ippure.com", "/v1/info",
            timeout=timeout, extra_headers={"Accept": "application/json"},
        )
    except ProbeError as exc:
        return {"status": "error", "error": str(exc)}
    if status != 200:
        return {"status": "error", "error": f"IPPure 返回 HTTP {status}"}
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return {"status": "error", "error": "IPPure 返回内容不是 JSON"}
    fraud = data.get("fraudScore")
    try:
        fraud = int(fraud) if fraud is not None else None
    except (TypeError, ValueError):
        fraud = None
    return {
        "status": "ok",
        "ip": data.get("ip"),
        "fraud_score": fraud,
        "is_residential": bool(data.get("isResidential")),
        "is_broadcast": bool(data.get("isBroadcast")),
        "raw": data,
    }


def check_scamalytics(ip: str, timeout: float = 15.0) -> dict:
    """Scamalytics：解析 Fraud Score 与标记为 Yes 的项。"""
    url = f"https://scamalytics.com/ip/{ip}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, headers=BROWSER_HEADERS)
        html = resp.text
    except Exception as exc:
        return {"status": "error", "error": str(exc)}
    if _looks_like_captcha(html):
        return {"status": "unknown", "error": "遇到人机验证，跳过此项"}
    score_match = _FRAUD_SCORE_RE.search(html)
    fraud = int(score_match.group(1)) if score_match else None
    risk_yes = [name.strip() for name in _RISK_YES_RE.findall(html)]
    blacklist_hits = sorted(set(risk_yes) & SCAMALYTICS_BLACKLIST)
    return {
        "status": "ok",
        "fraud_score": fraud,
        "risk_yes": risk_yes,
        "blacklist_hits": blacklist_hits,
        "is_server": "Server" in risk_yes,
    }


def check_proxycheck(ip: str, timeout: float = 10.0) -> dict:
    """proxycheck.io：免 key 每天约 100 次。"""
    url = f"https://proxycheck.io/v2/{ip}?vpn=1&asn=1&risk=1"
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers={"User-Agent": config.BROWSER_UA})
        data = resp.json()
    except Exception as exc:
        return {"status": "error", "error": str(exc)}
    entry = data.get(ip) if isinstance(data, dict) else None
    if not isinstance(entry, dict):
        return {"status": "error", "error": "proxycheck 返回格式异常"}
    risk = entry.get("risk")
    try:
        risk = int(risk) if risk is not None else None
    except (TypeError, ValueError):
        risk = None
    return {
        "status": "ok",
        "proxy": entry.get("proxy"),
        "type": entry.get("type"),
        "risk": risk,
        "asn": entry.get("asn"),
        "is_residential": entry.get("type") in ("Residential", "Wireless", "Business"),
    }


def check_ping0(ip: str, timeout: float = 15.0) -> dict:
    """ping0.cc：页面含 line-iptype、line-nativeip、riskcurrent 等块。
    经常返回阿里云验证码 / Turnstile，检测到就标未知并跳过。"""
    url = f"https://ping0.cc/ip/{ip}"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(url, headers=BROWSER_HEADERS)
        html = resp.text
    except Exception as exc:
        return {"status": "error", "error": str(exc)}
    if _looks_like_captcha(html):
        return {"status": "unknown", "error": "遇到人机验证，跳过此项"}
    ip_type = _extract_line_block(html, "line-iptype")
    native = _extract_line_block(html, "line-nativeip")
    risk_text = _extract_line_block(html, "riskcurrent")
    risk = None
    if risk_text:
        match = re.search(r"(\d+)", risk_text)
        risk = int(match.group(1)) if match else None
    return {
        "status": "ok",
        "ip_type": ip_type,
        "native": native,
        "risk": risk,
        "is_residential": bool(ip_type and "住宅" in ip_type or ip_type and "residential" in ip_type.lower()),
        "is_native": bool(native and ("原生" in native or "native" in native.lower())),
    }


def _looks_like_captcha(html: str) -> bool:
    lowered = html.lower()
    return any(marker in lowered for marker in CAPTCHA_MARKERS)


def _extract_line_block(html: str, block_id: str) -> str | None:
    pattern = re.compile(
        r'id=["\']' + re.escape(block_id) + r'["\'][^>]*>(.*?)</',
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(html)
    if not match:
        return None
    text = re.sub(r"<[^>]+>", "", match.group(1))
    return text.strip() or None


# -- 综合判定 --
def max_risk_score(checks: dict) -> int:
    """各网站风险分中的最大值（用于 0-100 评分：100 减去最大值）。"""
    risks = []
    for key in ("ippure", "scamalytics", "proxycheck", "ping0"):
        entry = checks.get(key) or {}
        if entry.get("status") != "ok":
            continue
        risk = entry.get("fraud_score") if key in ("ippure", "scamalytics") else entry.get("risk")
        if isinstance(risk, (int, float)):
            risks.append(int(risk))
    return max(risks) if risks else 0


def evaluate(checks: dict, criteria: dict) -> tuple[bool, list[str]]:
    """按用户选择的质量条件判定。返回 (是否通过, 未通过原因列表）。
    某网站查询失败（error/unknown）只跳过该项，不判失败。"""
    failures = []

    def require(cond, reason):
        if cond:
            failures.append(reason)

    ipapi = checks.get("ipapi") or {}
    if criteria.get("require_residential") and ipapi.get("status") == "ok":
        require(ipapi.get("hosting"), "ip-api：机房 IP（hosting=true）")
        require(ipapi.get("proxy"), "ip-api：被识别为代理（proxy=true）")
    if criteria.get("require_not_proxy") and ipapi.get("status") == "ok":
        require(ipapi.get("proxy"), "ip-api：被识别为代理（proxy=true）")

    ippure = checks.get("ippure") or {}
    if ippure.get("status") == "ok":
        if criteria.get("require_residential"):
            require(not ippure.get("is_residential"), "IPPure：不是家宽 IP")
        if criteria.get("require_native"):
            require(ippure.get("is_broadcast"), "IPPure：非原生 IP（isBroadcast=true）")

    scamalytics = checks.get("scamalytics") or {}
    if scamalytics.get("status") == "ok":
        if criteria.get("require_clean_blacklist"):
            hits = scamalytics.get("blacklist_hits") or []
            require(bool(hits), f"Scamalytics：命中黑名单（{','.join(hits)}）")
        if criteria.get("require_residential"):
            require(scamalytics.get("is_server"), "Scamalytics：标记为 Server（机房）")

    proxycheck = checks.get("proxycheck") or {}
    if proxycheck.get("status") == "ok":
        if criteria.get("require_not_proxy"):
            require(proxycheck.get("proxy") == "yes", "proxycheck：被识别为代理")
        if criteria.get("require_residential"):
            require(not proxycheck.get("is_residential"), "proxycheck：类型不是家宽/无线/商宽")

    ping0 = checks.get("ping0") or {}
    if ping0.get("status") == "ok":
        if criteria.get("require_residential"):
            require(not ping0.get("is_residential"), "ping0：类型不是住宅")
        if criteria.get("require_native"):
            require(ping0.get("is_native") is False, "ping0：非原生 IP")

    fraud_max = criteria.get("fraud_max")
    if fraud_max is not None:
        worst = max_risk_score(checks)
        require(worst > fraud_max, f"纯净度不达标：最高风险分 {worst}，要求 ≤{fraud_max}")

    latency_max = criteria.get("latency_max_ms")
    latency = criteria.get("latency_ms")
    if latency_max is not None and latency is not None:
        require(latency > latency_max, f"延迟超标：{latency:.0f}ms，要求 ≤{latency_max}ms")

    return (not failures), failures
