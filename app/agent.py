"""Agent 接口（/agent/*）：供浏览器里的静态空间直接调用 VPS。

与原来的 /api/ 管理接口完全分离：
- 鉴权：Authorization: Bearer <Agent 令牌>，令牌只存 SHA-256 哈希，
  校验用常量时间比较；失败只返回 401，绝不触发任何锁定计数。
- 登录 session 不能调 /agent/；Agent 令牌不能调 /api/。
- 限流：每分钟 60 次，按来源 IP 计（X-Forwarded-For 第一个地址）；
  超限返回 429，不锁定。
- CORS：只允许配置文件里的源；不带 credentials；预检返回 204。
- 访问日志只记方法、路径、状态码，绝不记 token 或 Authorization 头。
"""
import hashlib
import hmac
import logging
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, ValidationError, field_validator, model_validator
from starlette.middleware.base import BaseHTTPMiddleware

from . import accounts, config, countries, security
from .detectors import DETECTORS
from .exporters import FORMATS, format_clash_party_override, format_for_copy
from .isp import ISP_LISTS
from .urclient import URClient, URNetworkError

logger = logging.getLogger("urfilter")

REGIONS_CACHE_TTL = 600  # 地区枚举缓存 10 分钟（与 /api/regions 一致）
ACCOUNT_ADD_PER_HOUR = 10  # /agent/accounts：每个来源 IP 每小时最多添加 10 次
LOCATIONS_CACHE_TTL = 600  # 国家列表缓存 10 分钟：/agent/options 被空间频繁调
# 国家列表缓存（模块级，测试可直接改时间戳模拟过期；失败不缓存）。
_locations_cache = {"at": 0.0, "data": None}

# 已知检测网站 id（/agent/runs 的 detectors 白名单）。
KNOWN_DETECTOR_IDS = {d["id"] for d in DETECTORS}
# fraud_max 只允许这几个档位或 null（null = 不限）。
FRAUD_MAX_CHOICES = {15, 25, 40, 60}


def _cached_locations():
    """国家列表（10 分钟缓存；URnetwork 接口失败时不缓存，直接抛错）。"""
    now = time.time()
    if _locations_cache["data"] is not None and now - _locations_cache["at"] < LOCATIONS_CACHE_TTL:
        return _locations_cache["data"]
    locations = URClient.get_locations()
    _locations_cache["at"] = now
    _locations_cache["data"] = locations
    return locations


# ------------------------------------------------------------------ /runs 参数校验
class AgentRunConfig(BaseModel):
    """POST /agent/runs 的请求体：白名单字段 + 类型和范围校验。

    未知字段直接拒绝（extra="forbid"）。confirm_wait_sec 不填时用引擎
    默认值 20（随机模式下引擎会把它补到 300）；填了才按 mode 校验范围。
    fraud_max=null 表示不限纯净度；latency_max_ms=null 表示不限延迟
    （不做延迟淘汰，engine 对 None 会跳过延迟判断）。"""

    model_config = ConfigDict(extra="forbid")

    country_location_id: str = ""
    country_code: str = ""
    region: str = ""
    isps: list[str] = []
    detectors: list[str] = ["ipapi", "ippure", "scamalytics"]
    require_residential: StrictBool = True
    require_native: StrictBool = False
    require_clean_blacklist: StrictBool = True
    require_not_proxy: StrictBool = True
    fraud_max: StrictInt | None = 25
    latency_max_ms: StrictInt | None = 3000
    mode: str = "fixed"
    max_attempts: StrictInt = 50
    confirm_wait_sec: StrictInt | None = None
    skip_used: StrictBool = True

    @field_validator("detectors")
    @classmethod
    def _check_detectors(cls, values):
        unknown = [d for d in values if d not in KNOWN_DETECTOR_IDS]
        if unknown:
            raise ValueError(f"未知的检测网站：{','.join(unknown)}")
        return values

    @field_validator("fraud_max")
    @classmethod
    def _check_fraud_max(cls, value):
        if value is not None and value not in FRAUD_MAX_CHOICES:
            raise ValueError("fraud_max 只能取 15/25/40/60 或 null")
        return value

    @field_validator("latency_max_ms")
    @classmethod
    def _check_latency(cls, value):
        if value is not None and not 300 <= value <= 10000:
            raise ValueError("latency_max_ms 只能取 300–10000 或 null（null=不限）")
        return value

    @field_validator("mode")
    @classmethod
    def _check_mode(cls, value):
        if value not in ("fixed", "random"):
            raise ValueError("mode 只能是 fixed 或 random")
        return value

    @field_validator("max_attempts")
    @classmethod
    def _check_max_attempts(cls, value):
        if not 1 <= value <= 200:
            raise ValueError("max_attempts 只能取 1–200")
        return value

    @model_validator(mode="after")
    def _check_confirm_wait(self):
        if self.confirm_wait_sec is None:
            return self
        if self.mode == "fixed":
            if not 10 <= self.confirm_wait_sec <= 600:
                raise ValueError("固定模式 confirm_wait_sec 只能取 10–600")
        elif not 300 <= self.confirm_wait_sec <= 1800:
            raise ValueError("随机模式 confirm_wait_sec 只能取 300–1800")
        return self


def validate_run_config(body: dict) -> dict:
    """校验 /agent/runs 请求体，返回可直接传给 engine.start 的 dict。

    校验失败抛 ValueError（调用方转成 400）。"""
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    try:
        model = AgentRunConfig(**body)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
            for e in exc.errors()
        )
        raise ValueError(details) from exc
    cfg = model.model_dump()
    if cfg.get("confirm_wait_sec") is None:
        # 不填 = 用引擎默认值（DEFAULT_CONFIG 的 20；随机模式引擎会补到 300）。
        cfg.pop("confirm_wait_sec", None)
    # latency_max_ms 的 None 不能 pop：要透传给 engine 覆盖默认 3000，
    # engine 对 None 会跳过延迟淘汰（见 engine._test_proxy 与 evaluate）。
    return cfg


# ------------------------------------------------------------------ run_schema
# POST /agent/runs 请求体说明（/agent/options 返回，供空间前端按它生成请求体）。
# 字段名、默认值、是否必填从 AgentRunConfig.model_fields 取（防漂移）；
# 可选值直接取模块常量（与校验器同一份来源）。
_RUN_SCHEMA_FIELDS = [
    {"name": "country_location_id", "type": "string",
     "description": "国家 location_id（/agent/options 国家列表里的 location_id）；与 country_code 二选一，以 location_id 为准（国家必须选）"},
    {"name": "country_code", "type": "string",
     "description": "国家代码（如 US）；与 country_location_id 二选一，以 location_id 为准（国家必须选）"},
    {"name": "region", "type": "string",
     "description": "州/省名，空字符串表示不限"},
    {"name": "isps", "type": "array[string]",
     "description": "运营商名数组（自定义关键词也放进这个数组），空数组表示不限"},
    {"name": "detectors", "type": "array[string]",
     "choices": sorted(KNOWN_DETECTOR_IDS),
     "description": "启用的检测网站 id"},
    {"name": "require_residential", "type": "boolean",
     "description": "要求家宽"},
    {"name": "require_native", "type": "boolean",
     "description": "要求原生 IP（桌面版“排除广播 IP”）"},
    {"name": "require_clean_blacklist", "type": "boolean",
     "description": "要求黑名单干净"},
    {"name": "require_not_proxy", "type": "boolean",
     "description": "要求未被识别为代理"},
    {"name": "fraud_max", "type": "integer|null",
     "choices": sorted(FRAUD_MAX_CHOICES), "nullable": True,
     "description": "纯净度上限（最高风险分），null 表示不限"},
    {"name": "latency_max_ms", "type": "integer|null",
     "min": 300, "max": 10000, "nullable": True,
     "description": "延迟上限（毫秒），null 表示不限（不做延迟淘汰）"},
    {"name": "mode", "type": "string",
     "choices": ["fixed", "random"],
     "description": "确认等待模式：fixed 固定 / random 随机"},
    {"name": "max_attempts", "type": "integer",
     "min": 1, "max": 200,
     "description": "最多尝试次数"},
    {"name": "confirm_wait_sec", "type": "integer|null", "nullable": True,
     "description": "确认等待秒数；null 用默认值；固定模式 10–600，随机模式 300–1800"},
    {"name": "skip_used", "type": "boolean",
     "description": "跳过已用过的提供商"},
]


def run_schema():
    """POST /agent/runs 请求体说明：字段名、类型、必填、默认值、可选值/范围、中文说明。

    字段集合、默认值、是否必填从 AgentRunConfig.model_fields 取，改模型
    不用改这里；可选值取模块常量，与校验器一致。"""
    fields = []
    for spec in _RUN_SCHEMA_FIELDS:
        model_field = AgentRunConfig.model_fields[spec["name"]]
        field = dict(spec)
        field["required"] = model_field.is_required()
        field["default"] = model_field.default
        fields.append(field)
    return {
        "fields": fields,
        "one_of": [["country_location_id", "country_code"]],
        "notes": [
            "国家必须选：country_location_id 与 country_code 二选一，以 location_id 为准；同时填且不一致返回 400",
            "未知字段会直接返回 400；数字字段请发 number，不要发字符串",
        ],
    }


# ------------------------------------------------------------------ 令牌
def new_agent_token_value():
    """生成至少 32 字节随机令牌（只在终端显示一次，数据库只存哈希）。"""
    return secrets.token_urlsafe(32)


def hash_agent_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_agent_token(store, token):
    """校验 Agent 令牌：常量时间比较；失败只返回 False，不做任何锁定计数。"""
    if not token:
        return False
    digest = hash_agent_token(token)
    for stored in store.get_active_agent_token_hashes():
        if hmac.compare_digest(digest, stored):
            return True
    return False


# ------------------------------------------------------------------ 限流
class RateLimiter:
    """固定窗口限流：每窗口（默认 60 秒）每 key 最多 limit 次。"""

    def __init__(self, limit_per_minute=60, window_seconds=60, time_fn=None):
        self.limit = max(1, int(limit_per_minute))
        self.window = window_seconds
        self._time = time_fn or time.time
        self._counts = {}

    def allow(self, key):
        now = self._time()
        window_start = int(now // self.window)
        entry = self._counts.get(key)
        if entry is None or entry[0] != window_start:
            if len(self._counts) > 10000:
                self._counts = {k: v for k, v in self._counts.items()
                                if v[0] == window_start}
            self._counts[key] = (window_start, 1)
            return True
        if entry[1] >= self.limit:
            return False
        self._counts[key] = (window_start, entry[1] + 1)
        return True

    def reset(self):
        self._counts.clear()


def client_ip(request):
    """来源 IP：X-Forwarded-For 第一个地址（后端只监听 127.0.0.1，
    前面只有 tailscale serve/funnel，不会被伪造）；没有时用直连地址。"""
    xff = request.headers.get("x-forwarded-for") or ""
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


# ------------------------------------------------------------------ CORS 与访问日志
def _log_agent_access(request, status_code):
    """访问日志：只记方法、路径、状态码，绝不记 token 或 Authorization 头。"""
    logger.info("agent %s %s -> %s", request.method, request.url.path, status_code)


class AgentCORSMiddleware(BaseHTTPMiddleware):
    """只给 /agent/* 加 CORS 头；预检（OPTIONS）直接返回 204，不进路由。"""

    async def dispatch(self, request, call_next):
        path = request.url.path
        if not path.startswith("/agent/"):
            return await call_next(request)
        origin = request.headers.get("origin") or ""
        allowed = bool(origin) and origin in config.agent_cors_origins()
        if request.method == "OPTIONS":
            response = Response(status_code=204)
            if allowed:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
                response.headers["Access-Control-Max-Age"] = "86400"
            _log_agent_access(request, 204)
            return response
        response = await call_next(request)
        if allowed:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        # 注意：这里故意不加 Access-Control-Allow-Credentials。
        _log_agent_access(request, response.status_code)
        return response


# ------------------------------------------------------------------ 视图（与 /api/ 同形，但只给 Agent 需要的字段）
def account_view(store, account, slots_total=None):
    """账号公开视图：只给 账号N、打码名、套餐、已用/总槽位，绝不含 API Key。"""
    proxies = store.list_proxies()
    used = sum(1 for p in proxies
               if p["account_id"] == account["id"] and p["status"] in ("testing", "qualified"))
    return {
        "id": account["id"],
        "label": account["label"],
        "masked_email": account.get("email_masked"),
        "network_name": account.get("network_name"),
        "plan_pro": bool(account.get("plan_pro")),
        "enabled": bool(account.get("enabled")),
        "used_slots": used,
        "total_slots": slots_total,
        "created_at": account.get("created_at"),
    }


def lookup_proxy_token(store, client_id):
    """按 client_id 在账号里找代理 token（走 URnetwork 实时接口，与 /api/ 同逻辑）。"""
    proxy = store.get_proxy(client_id)
    if not proxy:
        return None
    account = store.get_account(proxy["account_id"])
    if not account:
        return None
    api_key = security.get_secret(f"account:{account['id']}:api_key")
    if not api_key:
        return None
    try:
        entries = URClient(api_key).get_proxies()["proxies"]
    except Exception:
        return None
    for entry in entries:
        pc = entry.get("proxy_client") or {}
        if entry.get("client_id") == client_id or pc.get("client_id") == client_id:
            return pc.get("auth_token") or entry.get("auth_token")
    return None


def _result_view(store, result):
    """结果列表视图（与 /api/results 同形）：代理 token 只给打码版，
    完整文本走 /agent/results/{id}（实时查 token）。"""
    out = dict(result)
    proxy_row = store.get_proxy(result.get("proxy_client_id") or "")
    out["proxy"] = {
        "host": (proxy_row or {}).get("host"),
        "http_port": (proxy_row or {}).get("http_port"),
        "https_port": (proxy_row or {}).get("https_port"),
        "token_masked": "****",
    }
    return out


def _slots_view(engine):
    """各账号槽位占用（总/已用/剩余），失败的账号按空处理。

    服务端已用数走 engine 的 30 秒缓存（空间每 3 秒轮询，不直接调
    URnetwork）；本地已用数直接读数据库。"""
    total = 0
    used = 0
    by_account = []
    for item in engine._clients():
        account = item["account"]
        slots = engine.slots_for(item["plan_pro"])
        server_used = engine.server_used_slots(item)
        local_used = engine.used_slots(account["id"])
        account_used = max(local_used, server_used)
        total += slots
        used += account_used
        by_account.append({
            "id": account["id"],
            "label": account["label"],
            "plan_pro": bool(item["plan_pro"]),
            "used": account_used,
            "total": slots,
        })
    return {"total": total, "used": used, "free": max(total - used, 0),
            "by_account": by_account}


def _resolve_location(cfg):
    """统一国家参数并写回 cfg：以 country_location_id 为准。

    - 只给 location_id：从国家列表查出对应国家代码，写回 cfg["country_code"]。
    - 同时给 country_code 且不一致：抛 ValueError（国家参数不一致，带两个值）。
    - 只给 country_code：按它查 location_id（查不到抛错）。
    - 两个都不给：抛 ValueError（请选择国家）。
    保证进 engine.start 的 cfg 里 location_id 与 country_code 永远一致。
    国家列表走 10 分钟缓存；拉取失败时抛错（国家参数无法校验）。"""
    location_id = (cfg.get("country_location_id") or "").strip()
    code = (cfg.get("country_code") or "").strip().upper()
    try:
        locations = _cached_locations()
    except Exception as exc:
        raise ValueError(f"获取国家列表失败，无法校验国家参数：{exc}") from exc
    if location_id:
        for loc in locations or []:
            if (loc.get("location_id") or "") == location_id:
                found_code = (loc.get("country_code") or "").upper()
                if code and code != found_code:
                    raise ValueError(
                        f"国家参数不一致：location_id 对应 {found_code}，"
                        f"country_code 是 {code}")
                cfg["country_code"] = found_code
                return location_id
        raise ValueError(f"找不到国家 location_id：{location_id}")
    if code:
        for loc in locations or []:
            if (loc.get("country_code") or "").upper() == code:
                return loc.get("location_id") or ""
        raise ValueError(f"找不到国家代码 {code}，请从国家列表里选择")
    raise ValueError("请选择国家")


# ------------------------------------------------------------------ 路由注册
def register_agent_routes(app, store, engine):
    """把 /agent/* 路由和 CORS 中间件挂到应用上。"""
    limiter = RateLimiter(config.AGENT_RATE_LIMIT_PER_MINUTE)

    def _agent_auth(request: Request):
        if not limiter.allow(client_ip(request)):
            raise HTTPException(status_code=429, detail="请求过于频繁，稍后再试")
        auth = request.headers.get("authorization") or ""
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise HTTPException(status_code=401, detail="缺少 Agent 令牌")
        if not verify_agent_token(store, token.strip()):
            raise HTTPException(status_code=401, detail="Agent 令牌无效")

    router = APIRouter(prefix="/agent", dependencies=[Depends(_agent_auth)])
    regions_cache = {}
    # 添加账号单独限流：每个来源 IP 每小时最多 10 次（授权码错误不触发任何锁定）。
    account_limiter = RateLimiter(ACCOUNT_ADD_PER_HOUR, window_seconds=3600)

    @router.post("/accounts")
    def agent_add_account(request: Request, body: dict):
        """手机页面添加账号：只接受授权码（5 分钟有效、一次性），在服务端换成
        API Key 并加密保存。不接受直接填 API Key，也没有删除/停用账号的接口。
        返回值只有账号的公开信息，绝不返回 JWT 或 API Key。"""
        if not account_limiter.allow(client_ip(request)):
            raise HTTPException(status_code=429, detail="添加账号太频繁，请一小时后再试")
        body = body or {}
        extra = set(body) - {"auth_code"}
        if extra:
            raise HTTPException(status_code=400, detail="只支持用授权码添加账号")
        try:
            existing = accounts.check_limit(store)
            api_key = accounts.api_key_from_code(body.get("auth_code"))
            added = accounts.add_with_api_key(store, api_key, existing)
        except (URNetworkError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        engine.invalidate_slots_cache()
        account = store.get_account(added["account_id"])
        out = {"ok": True,
               "account": account_view(store, account, engine.slots_for(bool(account.get("plan_pro")))),
               "max_accounts": config.MAX_ACCOUNTS}
        if added["notice"]:
            out["notice"] = added["notice"]
        return out

    @router.get("/options")
    def agent_options():
        """空间初始化用：国家、运营商、检测网站、复制格式、账号、默认参数。

        国家列表 10 分钟缓存（空间初始化时调，不必每次都问 URnetwork）。"""
        try:
            locations = _cached_locations()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"获取国家列表失败：{exc}")
        out = []
        for loc in locations or []:
            code = (loc.get("country_code") or "").upper()
            out.append({**loc, "country_code": code,
                        "name_zh": countries.chinese_name(code) or loc.get("name") or code})
        from .engine import DEFAULT_CONFIG
        return {
            "countries": countries.sort_countries(out),
            "isps": {code: [{"name": item["name"],
                             "recommended": bool(item.get("recommended")),
                             "regions": item.get("regions") or []}
                            for item in items]
                     for code, items in ISP_LISTS.items()},
            "detectors": [{"id": d["id"], "name": d["name"],
                           "required": bool(d.get("required")),
                           "supports": d.get("supports") or {},
                           "note": d.get("note") or ""} for d in DETECTORS],
            "formats": [{"id": fid, "label": label} for fid, label in FORMATS.items()],
            "max_accounts": config.MAX_ACCOUNTS,
            "daily_attempt_limit": config.DAILY_ATTEMPT_LIMIT or None,
            "accounts": [{**account_view(store, a, engine.slots_for(bool(a.get("plan_pro")))),
                          "daily_remaining": engine.daily_remaining(a)}
                         for a in store.list_accounts()],
            "defaults": {key: DEFAULT_CONFIG.get(key) for key in (
                "country_code", "isps", "detectors", "require_residential",
                "require_native", "require_clean_blacklist", "require_not_proxy",
                "fraud_max", "latency_max_ms", "mode", "max_attempts",
                "confirm_wait_sec", "skip_used")},
            # POST /agent/runs 请求体说明：空间按它生成请求体，避免字段名对不上。
            "run_schema": run_schema(),
        }

    @router.get("/regions")
    def agent_regions(location_id: str = "", country_code: str = ""):
        """某国的州/省列表（与 /api/regions 同逻辑，10 分钟缓存）。"""
        if not location_id:
            return {"regions": [], "error": "请先选择国家"}
        now = time.time()
        cached = regions_cache.get(location_id)
        if cached and now - cached[0] < REGIONS_CACHE_TTL:
            return {"regions": cached[1], "cached": True}
        clients = engine._clients()
        if not clients:
            return {"regions": [], "error": "请先添加账号"}
        try:
            providers = []
            exclude = []
            for _page in range(5):
                page = clients[0]["client"].find_providers(
                    location_id, exclude_client_ids=exclude, count=200)
                if not page:
                    break
                providers.extend(page)
                exclude.extend(p.get("client_id") for p in page if p.get("client_id"))
                if len(page) < 200:
                    break
        except Exception as exc:
            return {"regions": [], "error": f"枚举地区失败：{exc}"}
        counts = {}
        for p in providers:
            region = (p.get("region") or "").strip()
            if region:
                counts[region] = counts.get(region, 0) + 1
        regions = [{"name": name,
                    "label": countries.region_label(country_code, name),
                    "count": n}
                   for name, n in sorted(counts.items(), key=lambda kv: -kv[1])]
        regions_cache[location_id] = (now, regions)
        return {"regions": regions, "cached": False}

    @router.post("/runs")
    def agent_start_run(body: dict):
        """开始筛选：请求体先过白名单 + 类型范围校验，未知字段或越界直接 400。"""
        try:
            cfg = validate_run_config(body or {})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        try:
            cfg["country_location_id"] = _resolve_location(cfg)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        try:
            run_id = engine.start(cfg)
        except RuntimeError:
            raise HTTPException(status_code=409, detail="筛选已在运行")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "run_id": run_id}

    @router.get("/runs/current")
    def agent_current_run(since: int = 0):
        logs = engine.recent_logs()
        new_logs = [e for e in logs if e.get("seq", 0) > since]
        log_seq = max((e.get("seq", 0) for e in logs), default=0)
        return {
            "running": bool(engine.running),
            "run_id": engine.run_id,
            "stats": dict(engine.stats),
            "elapsed_sec": round(engine.elapsed_seconds(), 1),
            "slots": _slots_view(engine),
            "prompt": engine.prompt,
            "logs": new_logs,
            "log_seq": log_seq,
        }

    @router.post("/runs/current/answer")
    def agent_answer(body: dict):
        decision = (body or {}).get("decision")
        if decision not in ("keep", "drop"):
            raise HTTPException(status_code=400, detail="decision 必须是 keep 或 drop")
        if not engine.answer_prompt(decision):
            raise HTTPException(status_code=409, detail="当前没有等待回答的提示")
        return {"ok": True, "decision": decision}

    @router.post("/runs/current/stop")
    def agent_stop_run():
        engine.stop()
        return {"ok": True, "running": False}

    @router.get("/results")
    def agent_results():
        return [_result_view(store, r) for r in store.list_results()]

    @router.get("/results/{result_id}")
    def agent_result_text(result_id: int, format: str = "clash"):
        """按指定格式返回完整文本（含 token，用于复制）。"""
        result = store.get_result(result_id)
        if result is None:
            raise HTTPException(status_code=404, detail="找不到该结果")
        fmt = (format or "clash").lower()
        if fmt not in FORMATS:
            raise HTTPException(status_code=400, detail=f"不支持的格式：{fmt}")
        token = lookup_proxy_token(store, result["proxy_client_id"])
        if not token:
            raise HTTPException(status_code=404, detail="该代理的 token 已不可用")
        proxy_row = store.get_proxy(result["proxy_client_id"]) or {}
        full = dict(result)
        full["proxy"] = {
            "host": proxy_row.get("host"), "http_port": proxy_row.get("http_port"),
            "https_port": proxy_row.get("https_port"), "auth_token": token, "token": token,
        }
        try:
            if fmt == "clash_party":
                text = format_clash_party_override([full])
            else:
                text = format_for_copy(full, fmt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"id": result["id"], "format": fmt, "text": text}

    @router.post("/results/{result_id}/discard")
    def agent_discard_result(result_id: int):
        """放弃该结果并删除代理（先删服务端代理，再删本地记录）。"""
        result = store.get_result(result_id)
        if result is None:
            raise HTTPException(status_code=404, detail="找不到该结果")
        client_id = result.get("proxy_client_id") or ""
        removed = False
        if client_id:
            for item in engine._clients():
                if item["account"]["id"] != result.get("account_id"):
                    continue
                try:
                    item["client"].remove_client(client_id)
                    removed = True
                except Exception as exc:
                    logger.warning("Agent 放弃结果：删除代理 %s 失败：%s",
                                   client_id, type(exc).__name__)
                break
            store.update_proxy(client_id, status="deleted")
            engine.invalidate_slots_cache(result.get("account_id"))
        store.delete_result(result_id)
        return {"ok": True, "removed": removed}

    @router.get("/proxies")
    def agent_proxies():
        out = []
        for proxy in store.list_proxies():
            if proxy["status"] not in ("testing", "qualified"):
                continue
            account = store.get_account(proxy["account_id"])
            out.append({
                "client_id": proxy["client_id"],
                "account_id": proxy["account_id"],
                "account_label": account["label"] if account else "",
                "provider_client_id": proxy.get("provider_client_id"),
                "host": proxy.get("host"),
                "http_port": proxy.get("http_port"),
                "ip": proxy.get("ip"),
                "country": proxy.get("country"),
                "isp": proxy.get("isp"),
                "status": proxy["status"],
                "created_at": proxy.get("created_at"),
            })
        return out

    @router.post("/proxies/{client_id}/retest")
    def agent_retest_proxy(client_id: str):
        try:
            return engine.retest_proxy(client_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/subscription")
    def agent_subscription():
        sub = store.get_or_create_default_subscription()
        return {
            "id": sub["id"],
            "name": sub.get("name") or "",
            "format": sub.get("format") or "yaml",
            "created_at": sub.get("created_at"),
            "revoked": bool(sub.get("revoked")),
            "last_access_at": sub.get("last_access_at"),
            # 订阅走 8443 funnel → 18790：https://<主机名>:8443/s/<id>。
            "url": f"{config.subscription_base_url()}/s/{sub['id']}",
        }

    app.add_middleware(AgentCORSMiddleware)
    app.include_router(router)
