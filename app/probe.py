"""代理探测：自建 CONNECT 隧道 + TLS，精确计时。

代理不会返回 407 质询，没带认证直接断开连接，所以 CONNECT 请求里必须
抢先发送 Proxy-Authorization: Basic base64(token:x)。
延迟定义：从本机出发，经代理完整访问一次 HTTPS 的耗时（不是 ping）。
"""
import socket
import ssl
import time

from .security import basic_auth_header


class ProbeError(Exception):
    """探测失败（死节点、超时、隧道失败等）。"""


def connect_tunnel(proxy_host: str, proxy_port: int, token: str,
                   target_host: str, target_port: int = 443,
                   timeout: float = 8.0) -> ssl.SSLSocket:
    """建 CONNECT 隧道并完成 TLS 握手，返回已握手的 SSLSocket。"""
    try:
        sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    except OSError as exc:
        raise ProbeError(f"连不上代理 {proxy_host}:{proxy_port}：{exc}") from exc
    sock.settimeout(timeout)
    try:
        request = (
            f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
            f"Host: {target_host}:{target_port}\r\n"
            f"Proxy-Authorization: {basic_auth_header(token)}\r\n"
            "Proxy-Connection: keep-alive\r\n\r\n"
        )
        sock.sendall(request.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                raise ProbeError("代理在 CONNECT 后直接断开（可能未带认证）")
            response += chunk
        status_line = response.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if " 200 " not in f" {status_line} ":
            raise ProbeError(f"CONNECT 被拒：{status_line}")
        context = ssl.create_default_context()
        tls_sock = context.wrap_socket(sock, server_hostname=target_host)
        return tls_sock
    except ProbeError:
        try:
            sock.close()
        except OSError:
            pass
        raise
    except (OSError, ssl.SSLError) as exc:
        try:
            sock.close()
        except OSError:
            pass
        raise ProbeError(f"隧道/TLS 失败：{exc}") from exc


def https_get_via_proxy(proxy_host: str, proxy_port: int, token: str,
                        target_host: str, path: str = "/", timeout: float = 8.0,
                        extra_headers: dict | None = None) -> tuple[int, bytes, float]:
    """经代理发一次 HTTPS GET。返回 (状态码, 响应体, 耗时毫秒）。
    耗时从发 CONNECT 起算，到读完响应头和响应体为止。"""
    start = time.monotonic()
    tls_sock = connect_tunnel(proxy_host, proxy_port, token, target_host, 443, timeout)
    try:
        headers = [
            f"GET {path} HTTP/1.1",
            f"Host: {target_host}",
            "Connection: close",
        ]
        for key, value in (extra_headers or {}).items():
            headers.append(f"{key}: {value}")
        tls_sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode("latin-1"))
        raw = b""
        while True:
            try:
                chunk = tls_sock.recv(65536)
            except socket.timeout as exc:
                raise ProbeError(f"读响应超时（{timeout} 秒）") from exc
            if not chunk:
                break
            raw += chunk
            if len(raw) > 4 * 1024 * 1024:
                break
        elapsed_ms = (time.monotonic() - start) * 1000.0
        head, _, body = raw.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        try:
            status = int(status_line.split()[1])
        except (IndexError, ValueError):
            status = 0
        # 处理分块传输：只做最基本的解码，失败就返回原始体。
        if b"transfer-encoding: chunked" in head.lower():
            body = _decode_chunked(body)
        return status, body, elapsed_ms
    finally:
        try:
            tls_sock.close()
        except OSError:
            pass


def _decode_chunked(data: bytes) -> bytes:
    out = b""
    rest = data
    while rest:
        line, sep, rest = rest.partition(b"\r\n")
        if not sep:
            break
        try:
            size = int(line.strip().split(b";")[0], 16)
        except ValueError:
            break
        if size == 0:
            break
        out += rest[:size]
        rest = rest[size + 2:]
    return out


def probe_exit_ip(proxy_host: str, proxy_port: int, token: str,
                  timeout: float = 8.0) -> tuple[str, float]:
    """首测出口：经代理访问 https://api.ipify.org，返回 (出口 IP, 耗时毫秒）。
    超时即判死节点。"""
    status, body, elapsed_ms = https_get_via_proxy(
        proxy_host, proxy_port, token, "api.ipify.org", "/", timeout=timeout,
        extra_headers={"Accept": "text/plain"},
    )
    if status != 200:
        raise ProbeError(f"ipify 返回 HTTP {status}")
    ip = body.decode("ascii", "replace").strip()
    if not ip or "." not in ip:
        raise ProbeError(f"ipify 返回内容异常：{ip[:80]!r}")
    return ip, elapsed_ms
