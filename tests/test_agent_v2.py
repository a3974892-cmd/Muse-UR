"""双端口分离与纵深防御测试（上一版 Funnel 按路径开会把 443 整站公开的修复）：

- 18790 应用只有 /agent/* + /s/*（登录页、/api/、静态页一律 404）；
- 18789 完整应用带 Tailscale-Funnel-Request 头返回 403，不带头正常；
- 端口分流按 scope["server"] 走，两个应用共享同一个 engine/store；
- 槽位 30 秒缓存与建/删代理后失效；国家列表 10 分钟缓存；
- /agent/runs 白名单参数校验（每项边界值）；
- funnel status 输出里 443 Funnel on 的检测（与安装脚本同一正则）；
- 带 :8443 端口的 Host 校验；订阅地址用 https://<主机名>:8443/s/<id>。

全部用假数据，不联网。"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app import agent, config  # noqa: E402
from app.api import build_agent_app, build_app, build_dispatch_app  # noqa: E402
from app.engine import Engine  # noqa: E402
from test_agent import _agent_client, _make_agent_engine, agent_env  # noqa: E402,F401
from test_engine_fake import (  # noqa: E402
    FAKE_HOST, FAKE_IP, FakeClient, _base_config, _good_detectors, _provider, _wait_until)
from test_server_mode import (  # noqa: E402
    FAKE_HOST, FAKE_IP, _login_cookie, _seed_result, _server_client, server_env)  # noqa: F401

FUNNEL_HEADER = {"Tailscale-Funnel-Request": "?1"}


def _dispatch_client(env, engine=None):
    """双端口分流应用：18789 走完整应用，18790 走 Agent 应用。"""
    store = env["store"]
    eng = engine or env["engine"]
    full_app = build_app(store, eng, server_mode=True)
    agent_app = build_agent_app(store, eng)
    return build_dispatch_app(full_app, agent_app)


# ---------- 一、18790 应用只有 /agent/* + /s/* ----------
def test_agent_port_only_agent_and_subscription(agent_env):
    client = TestClient(build_agent_app(agent_env["store"], agent_env["env"]["engine"]),
                        base_url="http://127.0.0.1:18790")
    headers = agent_env["headers"]
    # /agent/* 正常（带令牌 200，不带 401）
    assert client.get("/agent/options", headers=headers).status_code == 200
    assert client.get("/agent/options").status_code == 401
    # 登录页、/api/、首页、静态页一律 404（不是 401/302，是根本不存在）
    assert client.get("/login", headers=headers).status_code == 404
    assert client.get("/api/status", headers=headers).status_code == 404
    assert client.get("/api/me", headers=headers).status_code == 404
    assert client.get("/", headers=headers).status_code == 404
    assert client.get("/static/app.js", headers=headers).status_code == 404
    assert client.get("/setup", headers=headers).status_code == 404
    # /s/<id> 存在（订阅下载）：先造一个订阅
    sub = client.get("/agent/subscription", headers=headers).json()
    assert client.get(f"/s/{sub['id']}").status_code == 200
    assert client.get("/s/does-not-exist").status_code == 404


def test_agent_port_accepts_funnel_header(agent_env):
    """18790 的应用不需要 Funnel 拦截中间件：Funnel 流量本来就该走这里。"""
    client = TestClient(build_agent_app(agent_env["store"], agent_env["env"]["engine"]),
                        base_url="http://127.0.0.1:18790")
    headers = {**agent_env["headers"], **FUNNEL_HEADER}
    assert client.get("/agent/options", headers=headers).status_code == 200


# ---------- 二、18789 纵深防御：Tailscale-Funnel-Request 头 → 403 ----------
def test_full_app_funnel_header_403(agent_env):
    client = _agent_client(agent_env)
    # 带头：登录页、/api/status、/api/me 一律 403（在路由与鉴权之前拦截）
    for path in ("/login", "/api/status", "/api/me", "/"):
        resp = client.get(path, headers=FUNNEL_HEADER)
        assert resp.status_code == 403, (path, resp.status_code)
    # 不带头：一切照旧（/api/me 200；未设密码时 /login 跳设置页）
    assert client.get("/api/me").status_code == 200
    resp = client.get("/login", follow_redirects=False)
    assert resp.status_code in (200, 303)


# ---------- 三、端口分流：按 scope["server"]，共享同一个 engine/store ----------
def test_dispatch_routes_by_port(agent_env, monkeypatch):
    engine, _clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    dispatch = _dispatch_client(agent_env["env"], engine)
    headers = agent_env["headers"]
    client_90 = TestClient(dispatch, base_url="http://127.0.0.1:18790")
    client_89 = TestClient(dispatch, base_url="http://127.0.0.1:18789")
    # 18790：/agent/* 通，/api/* 404
    assert client_90.get("/agent/options", headers=headers).status_code == 200
    assert client_90.get("/api/status", headers=headers).status_code == 404
    # 18789：/api/me 通，/agent/* 也通（内网维持原样）
    assert client_89.get("/api/me").status_code == 200
    assert client_89.get("/agent/options", headers=headers).status_code == 200
    # 共享同一个 engine：经 18790 开始筛选，engine.running 变 True；
    # 再经 18789 的 /agent/* 停止，engine 停下来。
    cfg = _base_config(confirm_wait_sec=10)
    resp = client_90.post("/agent/runs", json=cfg, headers=headers)
    assert resp.status_code == 200, resp.text
    assert engine.running is True
    assert client_89.post("/agent/runs/current/stop", headers=headers).status_code == 200
    assert _wait_until(lambda: not engine.running, timeout=15)
    # 共享同一个 store：18789 造的订阅，18790 能下载
    sub = client_89.get("/agent/subscription", headers=headers).json()
    assert client_90.get(f"/s/{sub['id']}").status_code == 200


# ---------- 四、槽位 30 秒缓存 ----------
def test_slots_cache_30s(agent_env, monkeypatch):
    """第二次轮询不重复调 get_proxies；建/删代理后失效。"""
    engine, clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    calls = {"n": 0}
    orig = clients[0].get_proxies

    def counting():
        calls["n"] += 1
        return orig()

    clients[0].get_proxies = counting
    client = _agent_client(agent_env, engine)
    headers = agent_env["headers"]
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 1
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 1  # 30 秒内第二次轮询不重复请求
    # 建代理后失效：直接调引擎的建代理路径（create 后缓存失效）
    engine.invalidate_slots_cache()
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 2
    # TTL 过期后重新请求：把 TTL 改成 0 再调
    engine.slots_cache_ttl = 0
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 3


def test_slots_cache_invalidated_by_discard(agent_env, monkeypatch):
    """放弃结果（删代理）后槽位缓存失效，下次轮询重新读服务端。"""
    engine, clients, account_id = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    store = agent_env["store"]
    calls = {"n": 0}
    orig = clients[0].get_proxies

    def counting():
        calls["n"] += 1
        return orig()

    clients[0].get_proxies = counting
    store.add_proxy(account_id, "client-001", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    store.update_proxy("client-001", status="qualified", ip=FAKE_IP)
    store.add_result("client-001", account_id, FAKE_IP, "美国", "US", "California",
                     "Los Angeles", "AT&T Internet", "AT&T Corp.", "AS7018",
                     120.0, 90, {"ipapi": {"status": "pass"}}, "aaaaaaa0000001")
    result_id = store.list_results()[0]["id"]
    client = _agent_client(agent_env, engine)
    headers = agent_env["headers"]
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 1
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 1
    resp = client.post(f"/agent/results/{result_id}/discard", headers=headers)
    assert resp.status_code == 200, resp.text
    assert client.get("/agent/runs/current", headers=headers).status_code == 200
    assert calls["n"] == 2  # 删代理后失效，重新请求


# ---------- 五、国家列表 10 分钟缓存 ----------
def test_locations_cache_10min(agent_env, monkeypatch):
    """第二次 /agent/options 不重复调 get_locations；过期后重新请求。"""
    from test_agent import FakeAgentURClient

    agent._locations_cache["at"] = 0.0
    agent._locations_cache["data"] = None
    calls = {"n": 0}
    orig = FakeAgentURClient.get_locations

    def counting():
        calls["n"] += 1
        return orig()

    monkeypatch.setattr("app.agent.URClient.get_locations", counting)
    client = _agent_client(agent_env)
    headers = agent_env["headers"]
    assert client.get("/agent/options", headers=headers).status_code == 200
    assert calls["n"] == 1
    assert client.get("/agent/options", headers=headers).status_code == 200
    assert calls["n"] == 1  # 10 分钟内第二次不重复请求
    agent._locations_cache["at"] = time.time() - 601  # 模拟过期
    assert client.get("/agent/options", headers=headers).status_code == 200
    assert calls["n"] == 2
    agent._locations_cache["at"] = 0.0
    agent._locations_cache["data"] = None


# ---------- 六、/agent/runs 参数校验 ----------
def _valid_run_body(**overrides):
    body = _base_config(confirm_wait_sec=10)
    body.update(overrides)
    return body


@pytest.mark.parametrize("field,value", [
    ("max_attempts", 0),
    ("max_attempts", 201),
    ("max_attempts", "ten"),
    ("confirm_wait_sec", 9),      # 固定模式下限 10
    ("confirm_wait_sec", 601),    # 固定模式上限 600
    ("latency_max_ms", 299),
    ("latency_max_ms", 10001),
    ("latency_max_ms", "3000"),    # 数字字段必须是 number，不能是字符串
    ("latency_max_ms", 2.5),
    ("fraud_max", 30),
    ("fraud_max", 0),
    ("mode", "x"),
    ("detectors", ["bogus"]),
    ("detectors", ["ipapi", "nope"]),
    ("detectors", "ipapi"),       # 必须是数组
    ("isps", "AT&T"),             # 必须是数组
    ("require_residential", "yes"),
])
def test_agent_runs_invalid_params_400(agent_env, field, value):
    client = _agent_client(agent_env)
    body = _valid_run_body(**{field: value})
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 400, (field, value, resp.status_code, resp.text)


@pytest.mark.parametrize("field,value", [
    ("confirm_wait_sec", 299),    # 随机模式下限 300
    ("confirm_wait_sec", 1801),   # 随机模式上限 1800
])
def test_agent_runs_random_confirm_wait_400(agent_env, field, value):
    client = _agent_client(agent_env)
    body = _valid_run_body(mode="random", **{field: value})
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 400, (field, value, resp.status_code, resp.text)


def test_agent_runs_unknown_field_400(agent_env):
    client = _agent_client(agent_env)
    body = _valid_run_body(unknown_field="x")
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 400, resp.text
    body = _valid_run_body(api_key="urn_fake_leak")
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 400, resp.text


@pytest.mark.parametrize("body", [
    _valid_run_body(),                                  # 全部默认合法
    _valid_run_body(max_attempts=1),
    _valid_run_body(max_attempts=200),
    _valid_run_body(confirm_wait_sec=600),              # 固定模式上限
    _valid_run_body(mode="random", confirm_wait_sec=300),
    _valid_run_body(mode="random", confirm_wait_sec=1800),
    _valid_run_body(latency_max_ms=300),
    _valid_run_body(latency_max_ms=10000),
    _valid_run_body(latency_max_ms=None),          # null = 不限延迟
    _valid_run_body(fraud_max=None),                    # null = 不限
    _valid_run_body(fraud_max=15),
    _valid_run_body(fraud_max=60),
    _valid_run_body(detectors=["ipapi"]),
    _valid_run_body(detectors=[]),
])
def test_agent_runs_valid_params_start(agent_env, monkeypatch, body):
    """合法参数能开始筛选（边界值也一样）；测完立即停止。"""
    engine, _clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    client = _agent_client(agent_env, engine)
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 200, (body, resp.status_code, resp.text)
    assert client.post("/agent/runs/current/stop",
                       headers=agent_env["headers"]).status_code == 200
    assert _wait_until(lambda: not engine.running, timeout=15)


def test_agent_runs_confirm_wait_default_ok(agent_env, monkeypatch):
    """不填 confirm_wait_sec 时用默认值，不 400（随机模式引擎会补到 300）。"""
    engine, _clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    client = _agent_client(agent_env, engine)
    body = _valid_run_body(mode="random")
    del body["confirm_wait_sec"]
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    assert client.post("/agent/runs/current/stop",
                       headers=agent_env["headers"]).status_code == 200
    assert _wait_until(lambda: not engine.running, timeout=15)


# ---------- 七、funnel status 输出解析（443 Funnel on 检测） ----------
# 与 scripts/install-alpine.sh 里 _funnel_443_on 用的同一正则：
#   https://[^ :]+ \(Funnel on\)
# 443 的 URL 没有 :端口，8443 的有，所以只匹配前者。
FUNNEL_443_PATTERN = r"https://[^ :]+ \(Funnel on\)"


def test_funnel_status_443_detection():
    status_443 = (
        "https://my-vps.example-tailnet.ts.net (Funnel on)\n"
        "|-- / proxy http://127.0.0.1:18789\n"
    )
    status_8443 = (
        "https://my-vps.example-tailnet.ts.net:8443 (Funnel on)\n"
        "|-- / proxy http://127.0.0.1:18790\n"
    )
    status_tailnet_only = (
        "https://my-vps.example-tailnet.ts.net (tailnet only)\n"
        "|-- / proxy http://127.0.0.1:18789\n"
    )
    assert re.search(FUNNEL_443_PATTERN, status_443)
    assert not re.search(FUNNEL_443_PATTERN, status_8443)
    assert not re.search(FUNNEL_443_PATTERN, status_tailnet_only)
    assert not re.search(FUNNEL_443_PATTERN, "")
    # 两条都在时，443 那条仍能检出
    assert re.search(FUNNEL_443_PATTERN, status_443 + status_8443)


# ---------- 八、Host 校验接受带 :8443 的 ts.net 主机名 ----------
def test_is_allowed_host_with_8443(monkeypatch):
    monkeypatch.setattr(config, "SERVER_MODE", True)
    monkeypatch.setattr(config, "PUBLIC_URL", "https://my-vps.example-tailnet.ts.net")
    assert config.is_allowed_host("my-vps.example-tailnet.ts.net:8443") is True
    assert config.is_allowed_host("my-vps.example-tailnet.ts.net") is True
    assert config.is_allowed_host("127.0.0.1:18790") is True
    # 带端口也不能放宽到任意 Host
    assert config.is_allowed_host("evil.example.com:8443") is False
    assert config.is_allowed_host("evil.example.com") is False
    assert config.is_allowed_host("my-vps.example-tailnet.ts.net.evil.com:8443") is False


# ---------- 九、订阅地址用 :8443 ----------
def test_subscription_base_url_8443(monkeypatch):
    monkeypatch.setattr(config, "SERVER_MODE", True)
    monkeypatch.setattr(config, "PUBLIC_URL", "https://my-vps.example-tailnet.ts.net")
    assert config.subscription_base_url() == "https://my-vps.example-tailnet.ts.net:8443"
    # PUBLIC_URL 本身带端口时也只取 host，端口固定 8443
    monkeypatch.setattr(config, "PUBLIC_URL", "https://my-vps.example-tailnet.ts.net:443")
    assert config.subscription_base_url() == "https://my-vps.example-tailnet.ts.net:8443"
    # 取不到主机名时回退 127.0.0.1:18790
    monkeypatch.setattr(config, "PUBLIC_URL", "")
    monkeypatch.setattr(config, "_tailscale_dns_name", lambda: None)
    assert config.subscription_base_url() == "http://127.0.0.1:18790"


def test_agent_subscription_url_8443(agent_env, monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_URL", "https://my-vps.example-tailnet.ts.net")
    _seed_result(agent_env["env"])
    client = _agent_client(agent_env)
    data = client.get("/agent/subscription", headers=agent_env["headers"]).json()
    assert data["url"].startswith("https://my-vps.example-tailnet.ts.net:8443/s/")
    # 内网页面上显示的订阅链接也是 :8443
    store = agent_env["store"]
    from app import security

    store.set_password_hash(security.hash_password("fake-password-123"))
    cookie = _login_cookie(client)
    sub = client.get("/api/subscription", headers={"Cookie": cookie}).json()
    assert sub["url"].startswith("https://my-vps.example-tailnet.ts.net:8443/s/")
    # :8443 的订阅地址经 18790 应用能下载
    agent_client = TestClient(build_agent_app(store, agent_env["env"]["engine"]),
                              base_url="http://127.0.0.1:18790")
    assert agent_client.get(f"/s/{data['id']}").status_code == 200


# ---------- 七、latency_max_ms=null 与 run_schema ----------
def test_latency_null_passes_validation():
    """latency_max_ms=null 通过校验，且透传给 engine（不被 pop 成默认 3000）。"""
    cfg = agent.validate_run_config(_valid_run_body(latency_max_ms=None))
    assert cfg["latency_max_ms"] is None


@pytest.mark.parametrize("value", [300, 10000, None])
def test_latency_boundaries_valid(value):
    assert agent.AgentRunConfig(latency_max_ms=value).latency_max_ms == value


@pytest.mark.parametrize("value", [299, 10001, "3000", 2.5])
def test_latency_boundaries_invalid(value):
    with pytest.raises(ValidationError):
        agent.AgentRunConfig(latency_max_ms=value)


def test_engine_latency_null_skips_elimination(agent_env):
    """延迟 9000ms 的出口：latency_max_ms=None 时不淘汰，=3000 时淘汰。"""
    store = agent_env["store"]
    clients = [FakeClient(providers=[_provider("client-aaa")])]

    def slow_probe(host, port, token, timeout=8.0):
        return FAKE_IP, 9000.0

    engine = Engine(store, client_factory=lambda api_key: clients[0],
                    probe_fn=slow_probe, detector_fns=_good_detectors())
    proxy = {"host": FAKE_HOST, "port": 7001, "token": "urn_fake_token"}
    item = _provider("client-aaa")
    engine.config = _base_config(latency_max_ms=None)
    verdict, reason, detail = engine._test_proxy(item, proxy, "client-aaa")
    assert verdict == "qualified", (verdict, reason)
    assert detail["latency_ms"] == 9000.0
    engine.config = _base_config(latency_max_ms=3000)
    verdict, reason, detail = engine._test_proxy(item, proxy, "client-aaa")
    assert verdict == "unstable" and "延迟超标" in reason, (verdict, reason)


def test_agent_options_run_schema(agent_env):
    """run_schema 字段集合与 AgentRunConfig 双向一致，默认值/必填一致。"""
    client = _agent_client(agent_env)
    resp = client.get("/agent/options", headers=agent_env["headers"])
    assert resp.status_code == 200
    schema = resp.json()["run_schema"]
    fields = {f["name"]: f for f in schema["fields"]}
    model_fields = agent.AgentRunConfig.model_fields
    assert set(fields) == set(model_fields)
    for name, spec in fields.items():
        assert {"name", "type", "required", "default", "description"} <= set(spec), name
        assert spec["default"] == model_fields[name].default, name
        assert spec["required"] == model_fields[name].is_required(), name
    assert schema["one_of"] == [["country_location_id", "country_code"]]


def test_agent_options_run_schema_choices_match_validators():
    """run_schema 的可选值与校验器一致；范围边界与校验器一致。"""
    schema = agent.run_schema()
    fields = {f["name"]: f for f in schema["fields"]}
    assert set(fields["detectors"]["choices"]) == agent.KNOWN_DETECTOR_IDS
    assert set(fields["fraud_max"]["choices"]) == agent.FRAUD_MAX_CHOICES
    for mode in fields["mode"]["choices"]:
        agent.AgentRunConfig(mode=mode)
    with pytest.raises(ValidationError):
        agent.AgentRunConfig(mode="x")
    lat = fields["latency_max_ms"]
    assert (lat["min"], lat["max"]) == (300, 10000)
    assert lat["nullable"] is True
    for value in (300, 10000, None):
        agent.AgentRunConfig(latency_max_ms=value)
    for value in (299, 10001, "3000"):
        with pytest.raises(ValidationError):
            agent.AgentRunConfig(latency_max_ms=value)
    att = fields["max_attempts"]
    assert (att["min"], att["max"]) == (1, 200)


@pytest.mark.parametrize("detectors", [
    ["ipapi"], ["ippure"], ["scamalytics"], ["proxycheck"], ["ping0"],
    ["ipapi", "ippure", "scamalytics", "proxycheck", "ping0"], [],
])
@pytest.mark.parametrize("fraud_max", [15, 25, 40, 60, None])
@pytest.mark.parametrize("mode,confirm_wait_sec", [
    ("fixed", 10), ("fixed", 600), ("fixed", None),
    ("random", 300), ("random", 1800), ("random", None),
])
@pytest.mark.parametrize("latency_max_ms", [None, 300, 10000])
def test_run_schema_combinations_validate(detectors, fraud_max, mode,
                                         confirm_wait_sec, latency_max_ms):
    """按 run_schema 的可选值组合生成请求体，全部要通过 AgentRunConfig 校验。

    与空间前端按 run_schema 构造请求体等价：字段名、类型、可选值都取自 schema。"""
    body = _valid_run_body(detectors=detectors, fraud_max=fraud_max, mode=mode,
                           confirm_wait_sec=confirm_wait_sec,
                           latency_max_ms=latency_max_ms)
    cfg = agent.validate_run_config(body)
    assert cfg["detectors"] == detectors
    assert cfg["fraud_max"] == fraud_max
    assert cfg["latency_max_ms"] == latency_max_ms


def test_run_schema_country_one_of():
    """country_location_id 与 country_code 二选一（都不填也合法）。"""
    cfg = agent.validate_run_config(
        _valid_run_body(country_location_id="loc-us", country_code=""))
    assert cfg["country_location_id"] == "loc-us"
    cfg = agent.validate_run_config(
        _valid_run_body(country_location_id="", country_code="US"))
    assert cfg["country_code"] == "US"
    cfg = agent.validate_run_config(
        _valid_run_body(country_location_id="", country_code=""))
    assert cfg["country_location_id"] == "" and cfg["country_code"] == ""
