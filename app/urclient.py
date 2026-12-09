"""URnetwork API 客户端（api.bringyour.com）。

已核实要点：
- 登录接口带头 Authorization: Bearer <API Key>。
- find-providers2 请求体必须是 specs 数组形状，否则返回空。
- 建代理返回 client_id、proxy_config_result（proxy_host、http_proxy_port、
  https_proxy_port、auth_token、http_proxy_url）；失败时 error.message。
- 错误信息要解析：槽位满、创建频率限制。
"""
import httpx

BASE_URL = "https://api.bringyour.com"

SLOT_FULL_MARKERS = ("limit of 1 active proxy is reached", "active proxy is reached")
RATE_LIMIT_MARKERS = ("new proxies a minute", "proxies a minute")


class URNetworkError(Exception):
    """URnetwork 接口错误。kind: slot_full / rate_limit / auth / api / network。"""

    def __init__(self, message, kind="api", status=None):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.status = status


def parse_error_kind(message: str) -> str:
    """按错误文本判断被拒原因。"""
    text = (message or "").lower()
    if any(m.lower() in text for m in SLOT_FULL_MARKERS):
        return "slot_full"
    if any(m.lower() in text for m in RATE_LIMIT_MARKERS):
        return "rate_limit"
    if "unauthorized" in text or "invalid" in text and "api key" in text:
        return "auth"
    return "api"


class URClient:
    def __init__(self, api_key: str | None = None, timeout: float = 30.0):
        self.api_key = api_key
        self.timeout = timeout

    # -- 内部 --
    def _headers(self, token: str | None = None):
        token = token or self.api_key
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @staticmethod
    def _error_message(data) -> str:
        """从响应体里取错误信息：error 字段 dict 取 message，str 直接用。
        没有 error 字段时返回空串。"""
        if not isinstance(data, dict):
            return ""
        err = data.get("error")
        if isinstance(err, dict):
            return err.get("message") or ""
        if isinstance(err, str):
            return err
        return ""

    def _request(self, method, path, token=None, json_body=None):
        url = BASE_URL + path
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.request(method, url, headers=self._headers(token), json=json_body)
        except httpx.RequestError as exc:
            raise URNetworkError(f"网络请求失败：{exc}", kind="network") from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        # 拒绝可能藏在 HTTP 200 的响应体里（error.message），所有响应都要检查
        # error 字段，不能只看状态码。成功响应里没有 error 字段，不受影响。
        message = self._error_message(data)
        if message:
            kind = "auth" if resp.status_code in (401, 403) else parse_error_kind(message)
            raise URNetworkError(message, kind=kind, status=resp.status_code)
        if resp.status_code >= 400:
            message = data.get("message", "") if isinstance(data, dict) else ""
            raise URNetworkError(message or f"HTTP {resp.status_code}",
                                 kind="api", status=resp.status_code)
        return data

    # -- 账号 --
    @staticmethod
    def code_login(auth_code: str) -> str:
        """授权码换 JWT。授权码在 https://ur.io/app/account/settings 生成，5 分钟有效。"""
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(f"{BASE_URL}/auth/code-login", json={"auth_code": auth_code})
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            message = (err or {}).get("message") if isinstance(err, dict) else str(err or f"HTTP {resp.status_code}")
            raise URNetworkError(message, kind=parse_error_kind(message), status=resp.status_code)
        jwt = data.get("by_jwt")
        if not jwt:
            raise URNetworkError("授权码换 JWT 失败：返回里没有 by_jwt", kind="api")
        return jwt

    @staticmethod
    def create_api_key(jwt: str, name: str = "URFilter") -> str:
        """JWT 换长期 API Key。"""
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{BASE_URL}/account/api-key",
                headers={"Authorization": f"Bearer {jwt}", "Content-Type": "application/json"},
                json={"name": name},
            )
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            message = (err or {}).get("message") if isinstance(err, dict) else str(err or f"HTTP {resp.status_code}")
            raise URNetworkError(message, kind=parse_error_kind(message), status=resp.status_code)
        api_key = data.get("api_key")
        if not api_key:
            raise URNetworkError("换 API Key 失败：返回里没有 api_key", kind="api")
        return api_key

    def get_user(self):
        """账号信息。"""
        data = self._request("GET", "/network/user")
        user = data.get("network_user", {}) or {}
        return {
            "user_id": user.get("user_id"),
            "email": user.get("user_auth"),
            "network_name": data.get("network_name") or user.get("network_name"),
            "raw": data,
        }

    def get_proxies(self):
        """账号代理与套餐。返回 {clients, plan_pro}。"""
        data = self._request("GET", "/network/proxies")
        clients = data.get("clients", []) or []
        plan = data.get("plan", {}) or {}
        proxies = [c for c in clients if c.get("proxy_client")]
        return {"clients": clients, "proxies": proxies, "plan_pro": bool(plan.get("pro")), "plan": plan}

    # -- 位置与提供商 --
    @staticmethod
    def get_locations():
        """国家列表（无需登录）。"""
        with httpx.Client(timeout=30.0) as client:
            resp = client.get(f"{BASE_URL}/network/provider-locations")
        resp.raise_for_status()
        data = resp.json()
        out = []
        for loc in data.get("locations", []) or []:
            if loc.get("location_type") == "country":
                out.append({
                    "location_id": loc.get("location_id"),
                    "country_code": loc.get("country_code"),
                    "name": loc.get("name"),
                    "provider_count": loc.get("provider_count", 0),
                })
        return out

    def find_providers(self, location_id: str, exclude_client_ids=None, count: int = 200):
        """枚举提供商。请求体必须是 specs 数组形状，否则返回空。
        翻页：把已拿到的 client_id 放进 exclude_client_ids 再请求。"""
        body = {
            "specs": [{"location_id": location_id}],
            "count": count,
            "exclude_client_ids": list(exclude_client_ids or []),
        }
        data = self._request("POST", "/network/find-providers2", json_body=body)
        providers = []
        for p in data.get("providers", []) or []:
            loc = p.get("location") or {}
            providers.append({
                "client_id": p.get("client_id"),
                "tier": p.get("tier"),
                "estimated_bytes_per_second": p.get("estimated_bytes_per_second"),
                "reputation_failed_names": p.get("reputation_failed_names") or [],
                "region": loc.get("region"),
                "city": loc.get("city"),
                "country_code": loc.get("country_code"),
                "raw": p,
            })
        return providers

    # -- 建 / 删代理 --
    def create_proxy(self, location_id: str | None = None, provider_client_id: str | None = None,
                     lock_caller_ip: bool = False):
        """建代理。固定模式传 provider_client_id（出口绑定在这户人家）；
        随机模式传 location_id。"""
        if provider_client_id:
            connect = {"client_id": provider_client_id}
        elif location_id:
            connect = {"location_id": location_id}
        else:
            raise ValueError("location_id 和 provider_client_id 至少要传一个")
        body = {
            "proxy_config": {
                "initial_device_state": {
                    "location": {"connect_location_id": connect}
                }
            }
        }
        if lock_caller_ip:
            body["proxy_config"]["lock_caller_ip"] = True
        data = self._request("POST", "/network/auth-client", json_body=body)
        result = data.get("proxy_config_result", {}) or {}
        created = {
            "client_id": data.get("client_id"),
            "proxy_host": result.get("proxy_host"),
            "http_proxy_port": result.get("http_proxy_port"),
            "https_proxy_port": result.get("https_proxy_port"),
            "auth_token": result.get("auth_token"),
            "http_proxy_url": result.get("http_proxy_url"),
            "raw": data,
        }
        missing = [k for k in ("client_id", "proxy_host", "http_proxy_port", "auth_token")
                   if not created.get(k)]
        if missing:
            client_id = created.get("client_id")
            if client_id:
                # 已建出代理但字段不全：先删掉这个代理，避免残留占用槽位。
                try:
                    self.remove_client(client_id)
                except Exception as exc:
                    raise URNetworkError(
                        f"建代理返回缺少必要字段（{','.join(missing)}），"
                        f"且清理残留代理失败：{exc}",
                        kind="api")
            raise URNetworkError(f"建代理返回缺少必要字段：{','.join(missing)}", kind="api")
        return created

    def remove_client(self, client_id: str):
        """删代理。"""
        return self._request("POST", "/network/remove-client", json_body={"client_id": client_id})
