"""Agent 接口（/agent/*）测试：鉴权隔离、限流、CORS、令牌只存哈希、
作废失效、推送内容不含 token、端点行为。全部用假数据，不联网。"""
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import agent, config  # noqa: E402
from app.api import build_app  # noqa: E402
from app.engine import Engine  # noqa: E402
from test_engine_fake import (  # noqa: E402
    FakeClient, _base_config, _good_detectors, _good_probe, _provider,
    _wait_until)
from test_server_mode import (  # noqa: E402
    FAKE_HOST, FAKE_IP, FAKE_TOKEN, _login_cookie, _seed_result,
    _server_client, server_env)

AGENT_TOKEN = "agent-test-token-0123456789abcdefXYZ"
WRONG_TOKEN = "agent-wrong-token-000000000000000000"


class FakeAgentURClient:
    """agent.py 用的假客户端：国家列表 + 代理 token 查找。"""

    def __init__(self, api_key):
        self.api_key = api_key

    @staticmethod
    def get_locations():
        return [
            {"location_id": "loc-us", "country_code": "US",
             "name": "United States", "provider_count": 120},
            {"location_id": "loc-jp", "country_code": "JP",
             "name": "Japan", "provider_count": 80},
        ]

    def get_proxies(self):
        return {"clients": [], "proxies": [{
            "client_id": "client-001",
            "proxy_client": {
                "client_id": "client-001",
                "auth_token": FAKE_TOKEN,
                "proxy_host": FAKE_HOST,
                "http_proxy_port": 7001,
                "https_proxy_port": 7002,
            },
        }], "plan_pro": False, "plan": {}}


@pytest.fixture
def agent_env(server_env, monkeypatch):
    """服务器模式 + 一个有效的 Agent 令牌；agent.py 的 URClient 也换成假的。"""
    env = server_env
    store = env["store"]
    store.create_agent_token(agent.hash_agent_token(AGENT_TOKEN))
    monkeypatch.setattr("app.agent.URClient", FakeAgentURClient)
    monkeypatch.setattr("app.security.get_secret", lambda name: "urn_fake_testkey")
    return {"env": env, "store": store, "token": AGENT_TOKEN,
            "headers": {"Authorization": f"Bearer {AGENT_TOKEN}"}}


def _agent_client(agent_env, engine=None):
    env = agent_env["env"]
    app = build_app(env["store"], engine or env["engine"], server_mode=True)
    return TestClient(app, base_url="http://127.0.0.1:18789")


def _make_agent_engine(store, monkeypatch, providers, plan_pro=False):
    """在已有 store 上建一个假引擎（复用 test_engine_fake 的 FakeClient）。"""
    clients = [FakeClient(providers=providers, plan_pro=plan_pro)]
    account_id = store.add_account("账号1", "uid-fake", "us******@example.com",
                                   "fake-net", plan_pro)
    engine = Engine(store, client_factory=lambda api_key: clients[0],
                    probe_fn=_good_probe, detector_fns=_good_detectors())
    engine._fake_clients = clients
    return engine, clients, account_id


# ---------- 鉴权 ----------
def test_agent_no_token_401(agent_env):
    client = _agent_client(agent_env)
    assert client.get("/agent/options").status_code == 401
    assert client.post("/agent/runs", json={}).status_code == 401
    assert client.get("/agent/results").status_code == 401


def test_agent_wrong_token_401_no_lockout(agent_env):
    """错令牌只返回 401，绝不碰登录页的全局锁定计数器。"""
    client = _agent_client(agent_env)
    store = agent_env["store"]
    assert store.failed_attempts(900) == 0
    resp = client.get("/agent/options",
                      headers={"Authorization": f"Bearer {WRONG_TOKEN}"})
    assert resp.status_code == 401
    assert store.failed_attempts(900) == 0
    # 乱试多次也不会锁定
    for _ in range(6):
        assert client.get("/agent/options",
                          headers={"Authorization": "Bearer nope"}).status_code == 401
    assert store.failed_attempts(900) == 0


def test_agent_token_cannot_call_api(agent_env):
    """Agent 令牌调 /api/ 管理接口必须被拒。
    注意：/api/me 本来就是不鉴权的公开状态接口（只报 authenticated: false），
    不在这里断言。"""
    client = _agent_client(agent_env)
    headers = agent_env["headers"]
    assert client.get("/api/status", headers=headers).status_code == 401
    assert client.get("/api/results", headers=headers).status_code == 401
    assert client.post("/api/run/stop", headers=headers).status_code == 401


def test_login_session_cannot_call_agent(agent_env):
    """登录 session 调 /agent/ 必须被拒；两套鉴权完全分离。"""
    from app import security

    store = agent_env["store"]
    store.set_password_hash(security.hash_password("fake-password-123"))
    client = _agent_client(agent_env)
    cookie = _login_cookie(client)
    assert client.get("/agent/options", headers={"Cookie": cookie}).status_code == 401
    # 同一个请求加上有效 Bearer 令牌就能进（session 不起作用，Bearer 起作用）
    assert client.get("/agent/options",
                      headers={"Cookie": cookie, **agent_env["headers"]}).status_code == 200


# ---------- 限流 ----------
def test_agent_rate_limit_429(agent_env, monkeypatch):
    """测试里把限额注入成 3：前 3 次 200，第 4 次 429。"""
    monkeypatch.setattr(config, "AGENT_RATE_LIMIT_PER_MINUTE", 3)
    client = _agent_client(agent_env)
    for _ in range(3):
        assert client.get("/agent/options",
                          headers=agent_env["headers"]).status_code == 200
    resp = client.get("/agent/options", headers=agent_env["headers"])
    assert resp.status_code == 429


def test_rate_limiter_window():
    """RateLimiter 本身：窗口内超限拒绝，窗口过去后恢复。"""
    now = [1000.0]
    limiter = agent.RateLimiter(2, window_seconds=60, time_fn=lambda: now[0])
    assert limiter.allow("1.2.3.4") is True
    assert limiter.allow("1.2.3.4") is True
    assert limiter.allow("1.2.3.4") is False
    assert limiter.allow("5.6.7.8") is True  # 不同 IP 不互相影响
    now[0] = 1061.0
    assert limiter.allow("1.2.3.4") is True


# ---------- CORS ----------
def test_agent_cors_preflight(agent_env, monkeypatch):
    monkeypatch.setattr(config, "AGENT_CORS_ORIGINS",
                        "https://space.example.com, https://other.example.org")
    client = _agent_client(agent_env)
    headers = agent_env["headers"]
    # 已配置源：预检 204 + Allow-Origin + Authorization 在允许头里，无 credentials
    resp = client.options("/agent/options", headers={
        "Origin": "https://space.example.com",
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "Authorization"})
    assert resp.status_code == 204
    assert resp.headers.get("access-control-allow-origin") == "https://space.example.com"
    assert "Authorization" in resp.headers.get("access-control-allow-headers", "")
    assert "access-control-allow-credentials" not in resp.headers
    # 未配置源：预检仍 204，但不返回 Allow-Origin
    resp = client.options("/agent/options", headers={
        "Origin": "https://evil.example.com",
        "Access-Control-Request-Method": "GET"})
    assert resp.status_code == 204
    assert "access-control-allow-origin" not in resp.headers
    # 实际请求：已配置源带 Allow-Origin，未配置源不带
    resp = client.get("/agent/options",
                      headers={**headers, "Origin": "https://space.example.com"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://space.example.com"
    assert "access-control-allow-credentials" not in resp.headers
    resp = client.get("/agent/options",
                      headers={**headers, "Origin": "https://evil.example.com"})
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers
    # 无 Origin 的请求也不带 Allow-Origin
    resp = client.get("/agent/options", headers=headers)
    assert "access-control-allow-origin" not in resp.headers


def test_agent_cors_empty_means_no_cross_origin(agent_env, monkeypatch):
    """AGENT_CORS_ORIGINS 为空 = 不允许任何跨域。"""
    monkeypatch.setattr(config, "AGENT_CORS_ORIGINS", "")
    client = _agent_client(agent_env)
    resp = client.options("/agent/options", headers={
        "Origin": "https://space.example.com",
        "Access-Control-Request-Method": "GET"})
    assert resp.status_code == 204
    assert "access-control-allow-origin" not in resp.headers


# ---------- 令牌只存哈希 / 作废 ----------
def test_agent_token_stored_as_hash_only(agent_env):
    store = agent_env["store"]
    token = agent_env["token"]
    assert store.get_active_agent_token_hashes() == [agent.hash_agent_token(token)]
    raw = open(store.db_path, "rb").read().decode("utf-8", errors="ignore")
    assert token not in raw


def test_agent_token_revoked(agent_env):
    store = agent_env["store"]
    client = _agent_client(agent_env)
    assert client.get("/agent/options",
                      headers=agent_env["headers"]).status_code == 200
    assert store.revoke_agent_tokens() == 1
    assert client.get("/agent/options",
                      headers=agent_env["headers"]).status_code == 401


def test_agent_token_cli_create_and_revoke(tmp_path, capsys):
    """--create-agent-token 只显示一次、只存哈希；--revoke-agent-token 作废后失效。"""
    import app.main as main_module
    from app import config as cfg

    saved = (cfg.DATA_DIR, cfg.DB_PATH, cfg.CONFIG_PATH, cfg.SECRET_FILE,
             cfg.MASTER_KEY_PATH, cfg.SERVER_MODE, cfg.PUBLIC_URL)
    try:
        data_dir = tmp_path / "cli-data"
        rc = main_module.main(["--create-agent-token", "--data-dir", str(data_dir)])
        assert rc == 0
        out = capsys.readouterr().out
        tokens = [line.strip() for line in out.splitlines()
                  if re.fullmatch(r"[A-Za-z0-9_-]{43}", line.strip() or " ")]
        assert len(tokens) == 1
        token = tokens[0]
        from app.store import Store
        store = Store(db_path=data_dir / "urfilter.db")
        assert agent.hash_agent_token(token) in store.get_active_agent_token_hashes()
        assert agent.verify_agent_token(store, token) is True
        raw = open(data_dir / "urfilter.db", "rb").read().decode("utf-8", errors="ignore")
        assert token not in raw
        # 作废
        rc = main_module.main(["--revoke-agent-token", "--data-dir", str(data_dir)])
        assert rc == 0
        assert "已作废 1 个" in capsys.readouterr().out
        store2 = Store(db_path=data_dir / "urfilter.db")
        assert store2.get_active_agent_token_hashes() == []
        assert agent.verify_agent_token(store2, token) is False
    finally:
        (cfg.DATA_DIR, cfg.DB_PATH, cfg.CONFIG_PATH, cfg.SECRET_FILE,
         cfg.MASTER_KEY_PATH, cfg.SERVER_MODE, cfg.PUBLIC_URL) = saved


# ---------- 访问日志不含 token ----------
def test_agent_access_log_has_no_token(agent_env, caplog):
    client = _agent_client(agent_env)
    with caplog.at_level(logging.INFO, logger="urfilter"):
        resp = client.get("/agent/options", headers=agent_env["headers"])
        assert resp.status_code == 200
    assert agent_env["token"] not in caplog.text
    assert FAKE_TOKEN not in caplog.text


# ---------- 推送内容不含 token ----------
def test_push_content_has_no_token(caplog):
    from app import push as push_module

    calls = []

    class Resp:
        status_code = 200

    def fake_post(url, **kwargs):
        calls.append({"url": url, "kwargs": kwargs})
        return Resp()

    result = {"ip": FAKE_IP, "country": "美国", "country_code": "US",
              "isp": "AT&T Internet", "score": 90,
              "proxy": {"host": FAKE_HOST, "token": FAKE_TOKEN}}
    notifier = push_module.PushNotifier("pushplus", "pushplus-fake-key",
                                        http_post=fake_post)
    assert notifier.notify_qualified(result) is True
    body = calls[0]["kwargs"]["json"]
    assert FAKE_TOKEN not in body["content"]
    assert "urn_fake" not in body["content"]
    assert "pushplus-fake-key" not in body["content"]
    assert "美国" in body["content"] and "AT&T" in body["content"]
    assert "90" in body["content"] and FAKE_IP in body["content"]
    # Server酱：desp 里同样不含 token，密钥只在 URL 里（官方格式），不在正文
    calls.clear()
    notifier2 = push_module.PushNotifier("serverchan", "serverchan-fake-key",
                                         http_post=fake_post)
    assert notifier2.notify_qualified(result) is True
    body2 = calls[0]["kwargs"]["data"]
    assert FAKE_TOKEN not in body2["desp"]
    assert "serverchan-fake-key" not in body2["desp"]
    # 推送失败不抛错、不记密钥
    def failing_post(url, **kwargs):
        raise RuntimeError("boom")

    with caplog.at_level(logging.INFO, logger="urfilter"):
        notifier3 = push_module.PushNotifier("pushplus", "pushplus-fake-key",
                                             http_post=failing_post)
        assert notifier3.notify_qualified(result) is False
    assert "pushplus-fake-key" not in caplog.text
    # 未配置时静默
    assert push_module.PushNotifier("", "").notify_qualified(result) is False
    assert push_module.PushNotifier("unknown-service", "k").notify_qualified(result) is False


# ---------- 端点行为 ----------
def test_agent_options(agent_env):
    client = _agent_client(agent_env)
    resp = client.get("/agent/options", headers=agent_env["headers"])
    assert resp.status_code == 200
    data = resp.json()
    assert data["countries"][0]["country_code"] == "US"
    us = [c for c in data["countries"] if c["country_code"] == "US"][0]
    assert us["name_zh"] == "美国"
    assert any(i["name"] == "AT&T" for i in data["isps"]["US"])
    assert any(d["id"] == "ipapi" for d in data["detectors"])
    assert any(f["id"] == "clash" for f in data["formats"])
    assert data["accounts"] == []
    assert data["defaults"]["mode"] in ("fixed", "random")
    assert "api_key" not in resp.text


def test_agent_regions(agent_env, monkeypatch):
    engine, _clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa", region="California")])
    client = _agent_client(agent_env, engine)
    resp = client.get("/agent/regions?location_id=loc-us&country_code=US",
                      headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    regions = resp.json()["regions"]
    assert any(r["name"] == "California" for r in regions)
    assert any("加利福尼亚" in r["label"] for r in regions)


def test_agent_runs_start_and_409(agent_env, monkeypatch):
    engine, _clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    client = _agent_client(agent_env, engine)
    cfg = _base_config(confirm_wait_sec=10)
    resp = client.post("/agent/runs", json=cfg, headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run_id"]
    assert client.post("/agent/runs", json=cfg,
                       headers=agent_env["headers"]).status_code == 409
    cur = client.get("/agent/runs/current", headers=agent_env["headers"]).json()
    assert cur["running"] is True
    assert cur["run_id"] == run_id
    assert cur["stats"]["attempts"] >= 0
    assert cur["slots"]["total"] == 1
    assert cur["log_seq"] > 0
    assert len(cur["logs"]) > 0
    # since 过滤：用当前 log_seq 再查，logs 为空
    cur2 = client.get(f"/agent/runs/current?since={cur['log_seq']}",
                      headers=agent_env["headers"]).json()
    assert cur2["logs"] == []
    assert client.post("/agent/runs/current/stop",
                       headers=agent_env["headers"]).status_code == 200
    assert _wait_until(lambda: not engine.running, timeout=15)


def test_agent_answer_no_prompt_409(agent_env):
    client = _agent_client(agent_env)
    resp = client.post("/agent/runs/current/answer", json={"decision": "keep"},
                       headers=agent_env["headers"])
    assert resp.status_code == 409
    resp = client.post("/agent/runs/current/answer", json={"decision": "maybe"},
                       headers=agent_env["headers"])
    assert resp.status_code == 400


def test_agent_results_masked(agent_env):
    _seed_result(agent_env["env"])
    client = _agent_client(agent_env)
    resp = client.get("/agent/results", headers=agent_env["headers"])
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["ip"] == FAKE_IP
    assert items[0]["proxy"]["token_masked"] == "****"
    assert FAKE_TOKEN not in resp.text
    assert "api_key" not in resp.text


def test_agent_result_text_format(agent_env):
    _seed_result(agent_env["env"])
    client = _agent_client(agent_env)
    items = client.get("/agent/results", headers=agent_env["headers"]).json()
    rid = items[0]["id"]
    resp = client.get(f"/agent/results/{rid}?format=clash", headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    assert FAKE_IP in resp.json()["text"]
    assert FAKE_TOKEN in resp.json()["text"]  # 复制用的完整文本含 token
    resp = client.get(f"/agent/results/{rid}?format=bogus", headers=agent_env["headers"])
    assert resp.status_code == 400
    assert client.get("/agent/results/99999",
                      headers=agent_env["headers"]).status_code == 404


def test_agent_discard_result(agent_env, monkeypatch):
    engine, clients, account_id = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    store = agent_env["store"]
    store.add_proxy(account_id, "client-001", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    store.update_proxy("client-001", status="qualified", ip=FAKE_IP)
    store.add_result("client-001", account_id, FAKE_IP, "美国", "US", "California",
                     "Los Angeles", "AT&T Internet", "AT&T Corp.", "AS7018",
                     120.0, 90, {"ipapi": {"status": "pass"}}, "aaaaaaa0000001")
    result_id = store.list_results()[0]["id"]
    client = _agent_client(agent_env, engine)
    resp = client.post(f"/agent/results/{result_id}/discard", headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["removed"] is True
    assert store.list_results() == []
    assert store.get_proxy("client-001")["status"] == "deleted"
    assert "client-001" in clients[0].removed
    assert client.post(f"/agent/results/{result_id}/discard",
                       headers=agent_env["headers"]).status_code == 404


def test_agent_proxies_and_retest(agent_env, monkeypatch):
    engine, clients, account_id = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    store = agent_env["store"]
    store.add_proxy(account_id, "client-001", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    store.update_proxy("client-001", status="qualified", ip=FAKE_IP)
    # FakeClient 默认 get_proxies 返回空列表，retest 需要它返回带 token 的条目
    clients[0].get_proxies = lambda: {"clients": [], "proxies": [{
        "client_id": "client-001",
        "proxy_client": {"client_id": "client-001", "auth_token": FAKE_TOKEN}}],
        "plan_pro": False, "plan": {}}
    client = _agent_client(agent_env, engine)
    proxies = client.get("/agent/proxies", headers=agent_env["headers"]).json()
    assert len(proxies) == 1
    assert proxies[0]["client_id"] == "client-001"
    assert proxies[0]["ip"] == FAKE_IP
    resp = client.post("/agent/proxies/client-001/retest", headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["ip"] == FAKE_IP
    assert resp.json()["latency_ms"] == 120.0
    assert client.post("/agent/proxies/no-such/retest",
                       headers=agent_env["headers"]).status_code == 400


def test_agent_subscription(agent_env):
    _seed_result(agent_env["env"])
    client = _agent_client(agent_env)
    resp = client.get("/agent/subscription", headers=agent_env["headers"])
    assert resp.status_code == 200
    data = resp.json()
    assert "/s/" in data["url"]
    # 订阅地址本身匿名可下载（funnel 对外开放 /s/）
    dl = client.get(f"/s/{data['id']}")
    assert dl.status_code == 200


def test_push_hooks_fire_on_run(agent_env, monkeypatch):
    """三个推送钩子：合格 → 槽满提示 → 结束，内容里不含 token。"""
    calls = []

    class RecorderNotifier:
        def __init__(self, service="", key="", http_post=None):
            self.service = service
            self.key = key

        def notify_qualified(self, result):
            calls.append(("qualified", result))
            return True

        def notify_prompt(self, prompt):
            calls.append(("prompt", prompt))
            return True

        def notify_run_end(self, stats, elapsed):
            calls.append(("run_end", stats, elapsed))
            return True

    monkeypatch.setattr("app.api.push.PushNotifier", RecorderNotifier)
    engine, _clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    client = _agent_client(agent_env, engine)
    resp = client.post("/agent/runs", json=_base_config(confirm_wait_sec=10),
                       headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    # 等槽满提示出现（1 个免费槽，筛出 1 个合格即满；确认等待 10 秒）
    assert _wait_until(lambda: engine.prompt is not None or not engine.running, timeout=25)
    assert engine.prompt is not None
    kinds = [c[0] for c in calls]
    assert "qualified" in kinds
    assert "prompt" in kinds
    # 推送给钩子的结果里不含 token 明文
    qualified = [c[1] for c in calls if c[0] == "qualified"][0]
    assert "token" not in (qualified.get("proxy") or {})
    assert FAKE_TOKEN not in json.dumps(qualified, ensure_ascii=False)
    # 回答 keep → 结束
    resp = client.post("/agent/runs/current/answer", json={"decision": "keep"},
                       headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    assert _wait_until(lambda: not engine.running, timeout=15)
    # run_end 钩子在 coordinator 的 finally 里跑，与 running=False 之间有竞态，
    # 等钩子本身而不是只等 running 变 False。
    assert _wait_until(lambda: "run_end" in [c[0] for c in calls], timeout=15)
    kinds = [c[0] for c in calls]
    assert "run_end" in kinds
    run_end = [c for c in calls if c[0] == "run_end"][0]
    assert run_end[1]["qualified"] == 1
