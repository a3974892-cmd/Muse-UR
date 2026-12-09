"""FastAPI 应用：REST 接口 + SSE 日志流 + 订阅下载地址。

本地模式：除订阅下载地址 /s/<id> 外，所有接口都校验 Host 头
（防 DNS rebinding）和随机接口密钥（请求头 X-URF-Token；SSE 用查询参数
?token=，因为 EventSource 不支持自定义头）。

服务器模式：除订阅下载地址 /s/<id>、设置页与登录接口外，所有接口和
SSE 都要求登录会话 Cookie（HttpOnly、SameSite=Strict、Secure）。
服务只监听 127.0.0.1，对外通过 tailscale serve 走 HTTPS 访问。
"""
import asyncio
import json
import os
import secrets
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from . import accounts, agent, config, countries, exporters, push, security
from .detectors import DETECTORS
from .engine import Engine
from .isp import ISP_LISTS
from .store import Store
from .urclient import URClient, URNetworkError

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# 地区列表缓存 TTL：10 分钟。
REGIONS_CACHE_TTL = 600

LATENCY_NOTE_LOCAL = "延迟是从本机经代理完整访问一次 HTTPS 的耗时，不是 ping；部署在服务器上时测出的是服务器到出口的延迟。"
LATENCY_NOTE_SERVER = "延迟为 VPS 到家宽出口的延迟：从 VPS 经代理完整访问一次 HTTPS 的耗时，不是 ping。"


def _check_host(request: Request):
    host = (request.headers.get("host") or "").lower()
    if not config.is_allowed_host(host):
        raise HTTPException(status_code=403, detail="Host 不允许")


def _rss_mb():
    """当前进程内存占用（MB）；取不到返回 None。"""
    try:
        with open("/proc/self/statm", "r", encoding="utf-8") as f:
            pages = int(f.read().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024, 1)
    except Exception:
        pass
    try:
        import resource  # 仅 Unix 有；Windows 上导入失败会落到下面的 except

        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None


def _public_account(account: dict, store: Store) -> dict:
    proxies = store.list_proxies()
    count = sum(1 for p in proxies
                if p["account_id"] == account["id"] and p["status"] in ("testing", "qualified"))
    return {
        "id": account["id"],
        "label": account["label"],
        "masked_email": account.get("email_masked"),
        "network_name": account.get("network_name"),
        "plan_pro": bool(account.get("plan_pro")),
        "enabled": bool(account.get("enabled")),
        "proxy_count": count,
        "created_at": account.get("created_at"),
    }


def _result_with_proxy(store: Store, result: dict, token_lookup) -> dict:
    """给结果补上代理连接信息（token 默认只给打码版）。"""
    out = dict(result)
    proxy_row = store.get_proxy(result["proxy_client_id"])
    token = token_lookup(result["proxy_client_id"]) if token_lookup else None
    out["proxy"] = {
        "host": (proxy_row or {}).get("host"),
        "http_port": (proxy_row or {}).get("http_port"),
        "https_port": (proxy_row or {}).get("https_port"),
        "token_masked": security.mask_token(token) if token else "****",
    }
    return out


def _token_lookup(store: Store, client_id):
    """按 client_id 在账号里找代理 token（走 URnetwork 实时接口）。

    用模块级的 URClient 名字，测试可 monkeypatch app.api.URClient。"""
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


def _full_results(store: Store):
    """带 token 的全部合格结果（供订阅生成用）。"""
    results = []
    for result in store.list_results():
        token = _token_lookup(store, result["proxy_client_id"])
        if not token:
            continue
        proxy_row = store.get_proxy(result["proxy_client_id"]) or {}
        full = dict(result)
        full["proxy"] = {
            "host": proxy_row.get("host"), "http_port": proxy_row.get("http_port"),
            "https_port": proxy_row.get("https_port"), "auth_token": token, "token": token,
        }
        results.append(full)
    return results


def register_subscription_route(app: FastAPI, store: Store):
    """挂载 GET /s/{sub_id}（订阅下载，只靠随机 ID 鉴权，不校验 Host 与
    登录；作废后返回 404）。18789 完整应用和 18790 Agent 应用共用这一份。"""

    @app.get("/s/{sub_id}")
    async def subscription_download(sub_id: str):
        sub = store.get_subscription(sub_id)
        if sub is None or sub.get("revoked"):
            raise HTTPException(status_code=404, detail="订阅不存在或已失效")
        store.touch_subscription(sub_id)
        results = _full_results(store)
        if (sub.get("format") or "yaml") == "base64":
            content = exporters.build_uri_list_subscription(results)
            return Response(content=content, media_type="text/plain",
                            headers={"Content-Disposition": 'attachment; filename="urfilter.txt"'})
        content = exporters.build_subscription_yaml(results)
        return Response(content=content, media_type="text/yaml",
                        headers={"Content-Disposition": 'attachment; filename="urfilter.yaml"'})

    return subscription_download


class FunnelBlockMiddleware(BaseHTTPMiddleware):
    """纵深防御（只挂在 18789 完整应用上）：Tailscale 对 Funnel 流量会强制
    设置 Tailscale-Funnel-Request 头（值 ?1，客户端无法伪造），带这个头
    的请求一律 403。18790 的应用不需要（它本来就没有敏感路由）。"""

    async def dispatch(self, request, call_next):
        if request.headers.get("tailscale-funnel-request") is not None:
            return PlainTextResponse("Funnel 流量不允许访问内网应用", status_code=403)
        return await call_next(request)


def create_app(store: Store, engine: Engine, server_mode: bool = False) -> FastAPI:
    app = FastAPI(title="URFilter", docs_url=None, redoc_url=None)
    subscribers = set()
    subscribers_lock = threading.Lock()

    def broadcast(event: dict):
        payload = json.dumps(event, ensure_ascii=False)
        with subscribers_lock:
            dead = set()
            for queue in subscribers:
                try:
                    queue.put_nowait(payload)
                except Exception:
                    dead.add(queue)
            # 原地修改：subscribers -= dead 会让名字变成局部变量，之后每次
            # 调用都报 UnboundLocalError，SSE 一条日志都发不出去。
            subscribers.difference_update(dead)

    engine.log_callback = broadcast

    # 纵深防御：带 Tailscale-Funnel-Request 头的请求一律 403（见
    # FunnelBlockMiddleware）。后加的中间件在最外层，先于路由与鉴权执行。
    app.add_middleware(FunnelBlockMiddleware)

    # Agent 接口（/agent/*，供浏览器里的静态空间调用；与 /api/ 鉴权完全分离）
    # + VPS 自推送（合格结果 / 槽位满 / 筛选结束三个事件）。
    agent.register_agent_routes(app, store, engine)
    push_notifier = push.PushNotifier(config.PUSH_SERVICE, config.PUSH_KEY)
    engine.on_qualified = push_notifier.notify_qualified
    engine.on_prompt = push_notifier.notify_prompt
    engine.on_run_end = push_notifier.notify_run_end

    # ---------- 鉴权 ----------
    def _get_session(request: Request):
        token = request.cookies.get(config.SESSION_COOKIE_NAME)
        if not token:
            return None
        row = store.get_session(security.hash_token(token))
        if row is None:
            return None
        if time.time() - row["last_seen"] > 600:
            store.touch_session(row["token_hash"])
        return row

    def _auth(request: Request, x_urf_token: str | None = Header(default=None)):
        _check_host(request)
        if server_mode:
            if _get_session(request) is None:
                raise HTTPException(status_code=401, detail="未登录或会话已过期")
        elif x_urf_token != config.API_TOKEN:
            raise HTTPException(status_code=401, detail="接口密钥不正确")

    def _sse_auth(request: Request, token: str | None = None):
        _check_host(request)
        if server_mode:
            if _get_session(request) is None:
                raise HTTPException(status_code=401, detail="未登录或会话已过期")
        elif token != config.API_TOKEN:
            raise HTTPException(status_code=401, detail="接口密钥不正确")

    def _require_server_mode():
        if not server_mode:
            raise HTTPException(status_code=404, detail="本地模式没有这个接口")

    def _subscription_url(sub_id: str) -> str:
        # 订阅走 8443 funnel → 18790：https://<主机名>:8443/s/<id>。
        return f"{config.subscription_base_url()}/s/{sub_id}"

    def _subscription_view(sub: dict) -> dict:
        return {
            "id": sub["id"],
            "name": sub.get("name") or "",
            "format": sub.get("format") or "yaml",
            "created_at": sub.get("created_at"),
            "revoked": bool(sub.get("revoked")),
            "last_access_at": sub.get("last_access_at"),
            "url": _subscription_url(sub["id"]),
        }

    # ---------- 页面 ----------
    @app.get("/")
    async def index(request: Request):
        _check_host(request)
        if server_mode:
            if not store.has_password():
                return RedirectResponse(url="/setup", status_code=303)
            if _get_session(request) is None:
                return FileResponse(WEB_DIR / "login.html", media_type="text/html")
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        html = html.replace("__URF_TOKEN__", "" if server_mode else config.API_TOKEN)
        html = html.replace("__URF_SERVER_MODE__", "true" if server_mode else "false")
        return Response(content=html, media_type="text/html")

    @app.get("/login")
    async def login_page(request: Request):
        _check_host(request)
        if not server_mode:
            return RedirectResponse(url="/", status_code=303)
        if not store.has_password():
            return RedirectResponse(url="/setup", status_code=303)
        return FileResponse(WEB_DIR / "login.html", media_type="text/html")

    @app.get("/setup")
    async def setup_page(request: Request, token: str | None = None):
        _check_host(request)
        if not server_mode:
            return RedirectResponse(url="/", status_code=303)
        if store.has_password():
            return RedirectResponse(url="/", status_code=303)
        if not token or not security.check_setup_token(token):
            return PlainTextResponse(
                "设置链接无效或已过期（15 分钟有效）。请查看服务日志获取新的"
                "设置链接，或重启服务后重新获取。",
                status_code=404,
            )
        return FileResponse(WEB_DIR / "setup.html", media_type="text/html")

    # ---------- 登录与会话（仅服务器模式） ----------
    @app.get("/api/me")
    async def me(request: Request):
        _check_host(request)
        if server_mode:
            return {
                "server_mode": True,
                "password_set": store.has_password(),
                "authenticated": _get_session(request) is not None,
            }
        return {"server_mode": False, "password_set": False, "authenticated": True}

    @app.post("/api/setup")
    async def setup_password(request: Request, body: dict):
        _require_server_mode()
        _check_host(request)
        if store.has_password():
            raise HTTPException(status_code=400, detail="登录密码已设置")
        token = (body.get("token") or "").strip()
        password = body.get("password") or ""
        if len(password) < config.PASSWORD_MIN_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"密码至少 {config.PASSWORD_MIN_LENGTH} 位",
            )
        if not security.verify_setup_token(token):
            raise HTTPException(status_code=400, detail="设置链接无效或已过期")
        store.set_password_hash(security.hash_password(password))
        return {"ok": True}

    @app.post("/api/login")
    async def login(request: Request, body: dict):
        _require_server_mode()
        _check_host(request)
        # 全局计数锁定：不按 IP 区分（X-Forwarded-For 可伪造）。
        if store.failed_attempts(config.LOCKOUT_WINDOW_SECONDS) >= config.LOCKOUT_MAX_ATTEMPTS:
            raise HTTPException(status_code=429, detail="输错次数过多，登录已锁定 15 分钟")
        password = body.get("password") or ""
        stored = store.get_password_hash()
        if not stored or not security.verify_password(password, stored):
            store.record_login_attempt(False)
            raise HTTPException(status_code=401, detail="密码不正确")
        store.record_login_attempt(True)
        store.clear_login_attempts()
        token = security.new_session_token()
        expires = time.time() + config.SESSION_TTL_SECONDS
        store.create_session(security.hash_token(token), expires)
        resp = JSONResponse({"ok": True})
        resp.set_cookie(
            config.SESSION_COOKIE_NAME, token,
            max_age=config.SESSION_TTL_SECONDS,
            httponly=True, secure=True, samesite="strict", path="/",
        )
        return resp

    @app.post("/api/logout")
    async def logout(request: Request):
        _require_server_mode()
        _check_host(request)
        token = request.cookies.get(config.SESSION_COOKIE_NAME)
        if token:
            store.delete_session(security.hash_token(token))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(config.SESSION_COOKIE_NAME, path="/")
        return resp

    @app.post("/api/change-password")
    async def change_password(request: Request, body: dict):
        _auth(request)
        _require_server_mode()
        current = body.get("current_password") or ""
        new = body.get("new_password") or ""
        if len(new) < config.PASSWORD_MIN_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"新密码至少 {config.PASSWORD_MIN_LENGTH} 位",
            )
        stored = store.get_password_hash()
        if not stored or not security.verify_password(current, stored):
            raise HTTPException(status_code=401, detail="当前密码不正确")
        store.set_password_hash(security.hash_password(new))
        current_token = request.cookies.get(config.SESSION_COOKIE_NAME)
        store.delete_all_sessions(
            except_hash=security.hash_token(current_token) if current_token else None
        )
        return {"ok": True}

    @app.get("/api/config")
    async def get_config(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        return {
            "latency_note": LATENCY_NOTE_SERVER if server_mode else LATENCY_NOTE_LOCAL,
            "server_mode": server_mode,
            "public_url": config.public_base_url() if server_mode else None,
        }

    @app.get("/api/status")
    async def get_status(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        accounts = [_public_account(a, store) for a in store.list_accounts()]
        total_slots = sum(20 if a["plan_pro"] else 1 for a in accounts if a["enabled"])
        used = sum(a["proxy_count"] for a in accounts if a["enabled"])
        return {
            "running": engine.running,
            "paused": engine.paused,
            "prompt": engine.prompt,
            "stats": dict(engine.stats),
            "elapsed_sec": engine.elapsed_seconds(),
            "slots": {"used": used, "total": total_slots},
            "accounts": accounts,
            "server_mode": server_mode,
            "memory_mb": _rss_mb(),
        }

    # -- 账号 --
    @app.get("/api/accounts")
    async def list_accounts(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        return [_public_account(a, store) for a in store.list_accounts()]

    @app.post("/api/accounts")
    async def add_account(request: Request, body: dict,
                          x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        mode = body.get("mode")
        try:
            # 先查上限再调 URnetwork，避免超限时白白生成一个 API Key。
            existing = accounts.check_limit(store)
            if mode == "code":
                api_key = accounts.api_key_from_code(body.get("auth_code"))
            elif mode == "key":
                api_key = body.get("api_key")
            else:
                raise ValueError("mode 必须是 code 或 key")
            added = accounts.add_with_api_key(store, api_key, existing)
            out = {"ok": True, "account": _public_account(store.get_account(added["account_id"]), store),
                   "max_accounts": config.MAX_ACCOUNTS}
            if added["notice"]:
                out["notice"] = added["notice"]
            return out
        except (URNetworkError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.patch("/api/accounts/{account_id}")
    async def patch_account(account_id: int, body: dict, request: Request,
                           x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        account = store.get_account(account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="找不到该账号")
        if "enabled" in body:
            store.update_account(account_id, enabled=1 if body["enabled"] else 0)
        return {"ok": True, "account": _public_account(store.get_account(account_id), store)}

    @app.delete("/api/accounts/{account_id}")
    async def delete_account(account_id: int, request: Request,
                            x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        account = store.get_account(account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="找不到该账号")
        security.delete_secret(f"account:{account_id}:api_key")
        store.delete_account(account_id)
        return {"ok": True}

    # -- 国家与运营商 --
    @app.get("/api/isp-lists")
    async def list_isps(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        return ISP_LISTS

    @app.get("/api/detectors")
    async def list_detectors(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        return DETECTORS

    @app.get("/api/countries")
    async def list_countries(request: Request, x_urf_token: str | None = Header(default=None)):
        """国家列表：中文名（英文代码）· N 个提供商；常用国家置顶，
        置顶组内部和其余国家都按提供商数量从多到少排序。"""
        _auth(request, x_urf_token)
        try:
            locations = URClient.get_locations()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"获取国家列表失败：{exc}")
        out = []
        for loc in locations or []:
            code = (loc.get("country_code") or "").upper()
            out.append({**loc,
                        "country_code": code,
                        "name_zh": countries.chinese_name(code) or loc.get("name") or code})
        return countries.sort_countries(out)

    # 地区列表缓存：location_id -> (取回时间, 地区列表)，10 分钟过期。
    _regions_cache: dict = {}

    @app.get("/api/regions")
    async def list_regions(request: Request, location_id: str = "",
                           country_code: str = "",
                           x_urf_token: str | None = Header(default=None)):
        """某国的州/省列表：按 location.region 汇总，显示“地区名 · N 个”，
        第一个是“不限”（前端固定加）。美国的州显示中文名 + 英文原名。
        枚举失败时返回空列表 + error，前端回退为可输入的文本框。"""
        _auth(request, x_urf_token)
        if not location_id:
            return {"regions": [], "error": "请先选择国家"}
        now = time.time()
        cached = _regions_cache.get(location_id)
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
        counts: dict = {}
        for p in providers:
            region = (p.get("region") or "").strip()
            if region:
                counts[region] = counts.get(region, 0) + 1
        regions = [{"name": name,
                    "label": countries.region_label(country_code, name),
                    "count": n}
                   for name, n in sorted(counts.items(), key=lambda kv: -kv[1])]
        _regions_cache[location_id] = (now, regions)
        return {"regions": regions, "cached": False}

    @app.post("/api/logs/clear")
    async def clear_logs(request: Request, x_urf_token: str | None = Header(default=None)):
        """清空日志历史：之后 SSE 重连不再重放旧日志，新日志正常记录和推送。"""
        _auth(request, x_urf_token)
        engine.clear_logs()
        return {"ok": True}

    # -- 筛选运行 --
    @app.post("/api/run/start")
    async def run_start(body: dict, request: Request,
                        x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        try:
            run_id = engine.start(body)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "run_id": run_id}

    @app.post("/api/run/stop")
    async def run_stop(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        engine.stop()
        return {"ok": True}

    @app.post("/api/run/answer")
    async def run_answer(body: dict, request: Request,
                         x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        decision = body.get("decision")
        if decision not in ("keep", "drop"):
            raise HTTPException(status_code=400, detail="decision 必须是 keep 或 drop")
        if not engine.answer_prompt(decision):
            raise HTTPException(status_code=400, detail="当前没有等待回答的提示")
        return {"ok": True}

    # -- 结果 --
    @app.get("/api/results")
    async def list_results(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        out = []
        for result in store.list_results():
            item = _result_with_proxy(store, result, None)
            out.append(item)
        return out

    @app.get("/api/results/{result_id}/copy")
    async def copy_result(result_id: int, fmt: str = "plain", request: Request = None,
                          x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        result = store.get_result(result_id)
        if result is None:
            raise HTTPException(status_code=404, detail="找不到该结果")
        token = _token_lookup(store, result["proxy_client_id"])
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
                text = exporters.format_clash_party_override([full])
            else:
                text = exporters.format_for_copy(full, fmt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"text": text}

    @app.get("/api/results/{result_id}/export")
    async def export_result(result_id: int, fmt: str = "txt", request: Request = None,
                            x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        result = store.get_result(result_id)
        if result is None:
            raise HTTPException(status_code=404, detail="找不到该结果")
        token = _token_lookup(store, result["proxy_client_id"])
        if not token:
            raise HTTPException(status_code=404, detail="该代理的 token 已不可用")
        proxy_row = store.get_proxy(result["proxy_client_id"]) or {}
        full = dict(result)
        full["proxy"] = {
            "host": proxy_row.get("host"), "http_port": proxy_row.get("http_port"),
            "https_port": proxy_row.get("https_port"), "auth_token": token, "token": token,
        }
        if fmt == "txt":
            content, media, name = exporters.build_txt([full]), "text/plain", f"urfilter-{result_id}.txt"
        elif fmt == "yaml":
            content, media, name = exporters.build_yaml([full]), "text/yaml", f"urfilter-{result_id}.yaml"
        elif fmt == "v2ray":
            content, media, name = exporters.build_v2ray_subscription([full]), "text/plain", f"urfilter-{result_id}.txt"
        else:
            raise HTTPException(status_code=400, detail="fmt 必须是 txt、yaml 或 v2ray")
        return Response(content=content, media_type=media,
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # -- 我的代理 --
    @app.get("/api/proxies")
    async def list_proxies(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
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

    @app.delete("/api/proxies/{client_id}")
    async def delete_proxy(client_id: str, request: Request,
                           x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        proxy = store.get_proxy(client_id)
        if proxy is None:
            raise HTTPException(status_code=404, detail="找不到该代理")
        account = store.get_account(proxy["account_id"])
        api_key = security.get_secret(f"account:{account['id']}:api_key") if account else None
        if api_key:
            try:
                URClient(api_key).remove_client(client_id)
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"删除失败：{exc}")
        store.update_proxy(client_id, status="deleted")
        engine.invalidate_slots_cache(proxy["account_id"])
        return {"ok": True}

    @app.post("/api/proxies/{client_id}/retest")
    async def retest_proxy(client_id: str, request: Request,
                           x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        try:
            return engine.retest_proxy(client_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/proxies/{client_id}/repin")
    async def repin_proxy(client_id: str, body: dict, request: Request,
                          x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        provider_client_id = (body.get("provider_client_id") or "").strip()
        if not provider_client_id:
            raise HTTPException(status_code=400, detail="请填写提供商 ID")
        try:
            return engine.repin_proxy(client_id, provider_client_id)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # -- 订阅（数据库持久化，重启不失效） --
    @app.get("/api/subscriptions")
    async def list_subscriptions(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        return [_subscription_view(s) for s in store.list_subscriptions()]

    @app.post("/api/subscriptions")
    async def create_subscription(request: Request, body: dict,
                                  x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        name = (body.get("name") or "").strip() or "订阅"
        fmt = body.get("format") or "yaml"
        if fmt not in ("yaml", "base64"):
            raise HTTPException(status_code=400, detail="format 必须是 yaml 或 base64")
        sub_id = secrets.token_urlsafe(24)
        store.create_subscription(sub_id, name, fmt)
        return {"ok": True, "subscription": _subscription_view(store.get_subscription(sub_id))}

    @app.post("/api/subscriptions/{sub_id}/revoke")
    async def revoke_subscription(sub_id: str, request: Request,
                                  x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        if store.get_subscription(sub_id) is None:
            raise HTTPException(status_code=404, detail="找不到该订阅")
        store.revoke_subscription(sub_id)
        return {"ok": True}

    @app.get("/api/subscription")
    async def get_subscription(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        sub = store.get_or_create_default_subscription()
        return _subscription_view(sub)

    @app.post("/api/subscription/regenerate")
    async def regenerate_subscription(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        old = store.get_or_create_default_subscription()
        store.revoke_subscription(old["id"])
        sub_id = secrets.token_urlsafe(24)
        store.create_subscription(sub_id, "默认订阅", "yaml")
        return _subscription_view(store.get_subscription(sub_id))

    # 订阅下载地址（/s/<id>，只靠随机 ID 鉴权；18790 的 Agent 应用共用同一份）。
    register_subscription_route(app, store)

    # -- SSE 日志流 --
    @app.get("/api/logs/stream")
    async def logs_stream(request: Request, token: str | None = None):
        _sse_auth(request, token)
        import queue as _queue

        q = _queue.Queue()
        with subscribers_lock:
            subscribers.add(q)
        for entry in engine.recent_logs():
            q.put_nowait(json.dumps(entry, ensure_ascii=False))

        async def generator():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.to_thread(q.get, True, 1.0)
                        yield f"data: {payload}\n\n"
                    except Exception:
                        yield ": heartbeat\n\n"
            finally:
                with subscribers_lock:
                    subscribers.discard(q)

        return StreamingResponse(generator(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # -- 退出 --
    @app.post("/api/exit")
    async def exit_app(request: Request, x_urf_token: str | None = Header(default=None)):
        _auth(request, x_urf_token)
        if server_mode:
            raise HTTPException(
                status_code=400,
                detail="服务器模式下请在 VPS 上停止服务（systemctl stop urfilter 或 rc-service urfilter stop），退出按钮不可用",
            )

        def _shutdown():
            time.sleep(0.5)
            try:
                engine.stop()
            except Exception:
                pass
            os._exit(0)

        threading.Thread(target=_shutdown, daemon=True).start()
        return {"ok": True, "message": "正在清理未确认代理后退出"}

    # 静态资源（app.js、style.css 等；首页走上面的 / 路由以注入 token）
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    return app


def build_app(store: Store | None = None, engine: Engine | None = None,
              server_mode: bool | None = None) -> FastAPI:
    store = store or Store()
    engine = engine or Engine(store)
    if server_mode is None:
        server_mode = config.SERVER_MODE
    return create_app(store, engine, server_mode=server_mode)


WEB_APP_DIR = Path(__file__).resolve().parent.parent / "web-app"


class _NoStoreIndexMiddleware(BaseHTTPMiddleware):
    """/app/ 下的 HTML 不缓存（更新代码后手机刷新就能拿到新页面），
    并且不向第三方发送 Referer（页面地址里没有秘密，但多一层保险）。"""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/app"):
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            ctype = response.headers.get("content-type", "")
            if ctype.startswith("text/html"):
                response.headers["Cache-Control"] = "no-cache"
        return response


def build_agent_app(store: Store | None = None, engine: Engine | None = None,
                    web_app_dir: Path | None = None) -> FastAPI:
    """只跑 /agent/*、/s/* 和 /app/ 的应用（监听 127.0.0.1:18790，给 funnel 8443 用）。

    没有登录页、没有 /api/：其他路径一律 404。
    /app/ 是手机操作页面（纯静态文件，web-app/ 目录）。它和 /agent/ 同源，
    不需要配置 CORS；页面本身不含任何秘密，令牌由用户在手机浏览器里填写。
    与 18789 的完整应用共享同一个 store/engine 实例，绝不另起引擎；
    推送钩子只由完整应用接上一次（这里不重复接）。"""
    store = store or Store()
    engine = engine or Engine(store)
    app = FastAPI(title="URFilter Agent", docs_url=None, redoc_url=None)
    agent.register_agent_routes(app, store, engine)
    register_subscription_route(app, store)

    web_app_dir = web_app_dir or WEB_APP_DIR
    if (web_app_dir / "index.html").is_file():
        @app.get("/app", include_in_schema=False)
        async def _app_redirect():
            return RedirectResponse(url="/app/", status_code=308)

        app.mount("/app", StaticFiles(directory=str(web_app_dir), html=True), name="web-app")
        app.add_middleware(_NoStoreIndexMiddleware)
    return app


def build_dispatch_app(full_app: FastAPI, agent_app: FastAPI,
                       agent_port: int = config.AGENT_PORT):
    """按本地监听端口分流的单一 ASGI 应用：一个 uvicorn 进程同时监听
    18789 和 18790，scope["server"] 就是连接进来的本地端口（uvicorn 从
    接受连接的 socket 上取本地地址，不是配置里的端口，所以分流可靠）。

    - 18790 → 只含 /agent/* + /s/* 的 Agent 应用；
    - 其他端口（18789）→ 完整应用；
    - lifespan 事件走完整应用。"""
    async def dispatch(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            server = scope.get("server") or (None, None)
            if server[1] == agent_port:
                await agent_app(scope, receive, send)
                return
        await full_app(scope, receive, send)
    return dispatch
