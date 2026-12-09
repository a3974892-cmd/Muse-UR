"""导出格式：把合格结果拼成各种客户端可直接用的配置。

Clash 节点必须写 tls: false（7xxx 是明文 HTTP 端口，写 true 连不上）。
Clash Party 覆写用 +proxies: / +proxy-groups: / +rules:（插入到原配置前面）。
导出的文件含 token，界面上要提示不能外传。
"""
import base64
import json

from .security import mask_token


def proxy_auth(result: dict) -> tuple[str, str]:
    """返回 (用户名, 密码)：用户名是 token，密码填 x。"""
    proxy = result.get("proxy") or {}
    token = proxy.get("auth_token") or proxy.get("token") or ""
    return token, "x"


def proxy_host_port(result: dict) -> tuple[str, int]:
    proxy = result.get("proxy") or {}
    host = proxy.get("host") or proxy.get("proxy_host") or ""
    port = proxy.get("http_port") or proxy.get("http_proxy_port") or 0
    return host, int(port)


def node_name(result: dict) -> str:
    country = result.get("country") or result.get("country_code") or "UR"
    isp = result.get("isp") or ""
    ip = result.get("ip") or ""
    name = f"UR-{country}-{isp}-{ip}".replace(" ", "")
    return name[:64]


def format_plain(result: dict) -> str:
    """地址:端口:用户名:密码"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"{host}:{port}:{user}:{password}"


def format_userpass_url(result: dict) -> str:
    """用户名:密码@地址:端口"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"{user}:{password}@{host}:{port}"


def format_http_url(result: dict) -> str:
    """http 链接"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"http://{user}:{password}@{host}:{port}"


def format_v2rayn(result: dict) -> str:
    """v2rayN 链接：http://base64(user:pass@host:port)#name"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    inner = f"{user}:{password}@{host}:{port}"
    encoded = base64.urlsafe_b64encode(inner.encode("utf-8")).decode("ascii").rstrip("=")
    return f"http://{encoded}#{node_name(result)}"


def format_clash_node(result: dict) -> str:
    """Clash / Mihomo 节点行。tls 必须是 false（7xxx 是明文 HTTP 端口）。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return (
        f"- name: \"{node_name(result)}\"\n"
        "  type: http\n"
        f"  server: {host}\n"
        f"  port: {port}\n"
        f"  username: {user}\n"
        f"  password: {password}\n"
        "  tls: false\n"
    )


def format_clash_party_override(results: list, group_name: str = "UR-住宅") -> str:
    """Clash Party 覆写（整段）：+proxies / +proxy-groups / +rules 插入到原配置前面。
    国内直连不通时节点可加 dialer-proxy，需用户自行改名。"""
    lines = ["+proxies:"]
    names = []
    for result in results:
        lines.append(format_clash_node(result).rstrip("\n"))
        names.append(node_name(result))
    lines.append("+proxy-groups:")
    lines.append(f"- name: \"{group_name}\"")
    lines.append("  type: select")
    lines.append("  proxies:")
    for name in names:
        lines.append(f"    - \"{name}\"")
    lines.append("+rules:")
    for name in names:
        lines.append(f"- IP-CIDR,0.0.0.0/0,\"{name}\",no-resolve")
    return "\n".join(lines) + "\n"


def format_singbox(result: dict) -> str:
    """sing-box 出站配置（JSON）。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    outbound = {
        "type": "http",
        "tag": node_name(result),
        "server": host,
        "server_port": port,
        "username": user,
        "password": password,
    }
    return json.dumps(outbound, ensure_ascii=False, indent=2)


def format_surge(result: dict) -> str:
    """Surge 代理行。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"{node_name(result)} = http, {host}, {port}, username={user}, password={password}"


def format_loon(result: dict) -> str:
    """Loon 节点行。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"{node_name(result)} = http, {host}, {port}, {user}, {password}"


def format_quantumultx(result: dict) -> str:
    """Quantumult X 节点行。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"http={host}:{port}, username={user}, password={password}, tag={node_name(result)}"


def format_xray(result: dict) -> str:
    """Xray 出站配置（JSON）。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    outbound = {
        "protocol": "http",
        "tag": node_name(result),
        "settings": {
            "servers": [
                {"address": host, "port": port, "users": [{"user": user, "pass": password}]}
            ]
        },
    }
    return json.dumps(outbound, ensure_ascii=False, indent=2)


def format_curl(result: dict) -> str:
    """curl 命令。"""
    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    return f"curl -x http://{user}:{password}@{host}:{port} https://api.ipify.org"


FORMATS = {
    "plain": ("地址:端口:用户名:密码", format_plain),
    "userpass": ("用户名:密码@地址:端口", format_userpass_url),
    "http_url": ("http 链接", format_http_url),
    "v2rayn": ("v2rayN 链接", format_v2rayn),
    "clash": ("Clash/Mihomo 节点行", format_clash_node),
    "clash_party": ("Clash Party 覆写（整段）", None),  # 需要全部结果，单独处理
    "singbox": ("sing-box", format_singbox),
    "surge": ("Surge", format_surge),
    "loon": ("Loon", format_loon),
    "qx": ("Quantumult X", format_quantumultx),
    "xray": ("Xray", format_xray),
    "curl": ("curl", format_curl),
}


def format_for_copy(result: dict, fmt: str) -> str:
    """取某一种复制格式的文本。clash_party 需要整段，调用方传全部结果时用
    format_clash_party_override。"""
    if fmt == "clash_party":
        return format_clash_party_override([result])
    entry = FORMATS.get(fmt)
    if entry is None or entry[1] is None:
        raise ValueError(f"未知格式：{fmt}")
    return entry[1](result)


def build_txt(results: list) -> str:
    """导出 txt：每行一个 http 链接。"""
    lines = ["# URFilter 导出（内含代理 token，不要外传）"]
    for result in results:
        lines.append(format_http_url(result))
    return "\n".join(lines) + "\n"


def build_yaml(results: list) -> str:
    """导出 yaml：Clash/Mihomo 订阅格式（proxies + proxy-groups）。"""
    lines = ["# URFilter 导出（内含代理 token，不要外传）", "proxies:"]
    names = []
    for result in results:
        lines.append(format_clash_node(result).rstrip("\n"))
        names.append(node_name(result))
    lines.append("proxy-groups:")
    lines.append("  - name: \"UR-住宅\"")
    lines.append("    type: select")
    lines.append("    proxies:")
    for name in names:
        lines.append(f"      - \"{name}\"")
    return "\n".join(lines) + "\n"


def build_v2ray_subscription(results: list) -> str:
    """导出 v2rayN 订阅：base64 编码的链接列表。"""
    links = [format_v2rayn(r) for r in results]
    raw = "\n".join(links)
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def build_subscription_yaml(results: list) -> str:
    """订阅下载地址返回的内容：Clash/Mihomo 订阅格式。"""
    return build_yaml(results)


def format_uri_line(result: dict) -> str:
    """单行代理 URI：http://<token>:x@<host>:<port>#<名字>。
    token 与名字做 URL 编码，方便小火箭等客户端直接导入。"""
    import urllib.parse

    host, port = proxy_host_port(result)
    user, password = proxy_auth(result)
    name = urllib.parse.quote(node_name(result), safe="")
    user_q = urllib.parse.quote(user, safe="")
    password_q = urllib.parse.quote(password, safe="")
    return f"http://{user_q}:{password_q}@{host}:{port}#{name}"


def build_uri_list_subscription(results: list) -> str:
    """订阅下载地址返回的内容：base64 编码的 URI 列表。
    明文是一行一个代理 URI，整份再 base64 编码（小火箭、v2rayN 等常用格式）。"""
    raw = "\n".join(format_uri_line(r) for r in results)
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def masked_summary(result: dict) -> str:
    """结果摘要（token 打码，用于日志与界面）。"""
    host, port = proxy_host_port(result)
    user, _ = proxy_auth(result)
    return f"{result.get('ip')} via {host}:{port} user={mask_token(user)}"
