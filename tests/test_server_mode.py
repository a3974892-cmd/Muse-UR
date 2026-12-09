"""服务器模式测试：密码哈希、登录锁定、会话、订阅持久化与作废、主密钥加密、
本地模式回归。全部用假数据（TEST-NET 203.0.113.x、urn_fake_...、
user@example.com），不联网，不碰真实账号。"""
import base64
import os
import stat
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import api as api_module  # noqa: E402
from app import config, security  # noqa: E402
from app.api import build_app  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.store import Store  # noqa: E402

FAKE_IP = "203.0.113.45"
FAKE_HOST = "203.0.113.10"
FAKE_TOKEN = "urn_fake_token_abc123"
PASSWORD = "fake-password-123"


class FakeURClient:
    """假 URnetwork 客户端：只返回固定的代理 token。"""

    def __init__(self, api_key):
        self.api_key = api_key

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
def server_env(tmp_path, monkeypatch):
    """切换到服务器模式 + 临时数据目录；测试后恢复。"""
    old_data_dir = config.DATA_DIR
    old_db = config.DB_PATH
    old_config = config.CONFIG_PATH
    old_secret = config.SECRET_FILE
    old_master = config.MASTER_KEY_PATH
    old_server = config.SERVER_MODE
    old_public = config.PUBLIC_URL
    config.apply_overrides(data_dir=str(tmp_path), server_mode=True, public_url="")
    security._fernet = None
    security._server_fernet = None
    security._secrets_cache = {}
    store = Store(db_path=tmp_path / "test.db")
    engine = Engine(store)
    monkeypatch.setattr(api_module, "URClient", FakeURClient)
    yield {"store": store, "engine": engine, "tmp": tmp_path}
    store.close()
    config.apply_overrides(data_dir=str(old_data_dir), server_mode=old_server,
                           public_url=old_public or None)
    config.DB_PATH = old_db
    config.CONFIG_PATH = old_config
    config.SECRET_FILE = old_secret
    config.MASTER_KEY_PATH = old_master
    security._fernet = None
    security._server_fernet = None
    security._secrets_cache = {}


def _server_client(env):
    """服务器模式 TestClient（Host 用 127.0.0.1:18789，通过 Host 校验）。"""
    app = build_app(env["store"], env["engine"], server_mode=True)
    return TestClient(app, base_url="http://127.0.0.1:18789")


@pytest.fixture
def fake_token_lookup(monkeypatch):
    """让订阅内容生成能取到假 token（只用于需要下载订阅内容的测试）。"""
    monkeypatch.setattr("app.security.get_secret", lambda name: "urn_fake_testkey")


def _login_cookie(client, password=PASSWORD):
    """登录并返回 Cookie 头值（直接取 set-cookie，不依赖 jar 的 Secure 处理）。"""
    resp = client.post("/api/login", json={"password": password})
    assert resp.status_code == 200, resp.text
    raw = resp.headers.get("set-cookie", "")
    assert "urf_session=" in raw
    assert "HttpOnly" in raw
    assert "Secure" in raw
    assert "SameSite=strict" in raw
    return raw.split(";", 1)[0]


def _auth_headers(cookie):
    return {"Cookie": cookie}


def _seed_result(env):
    """往库里放一个假的合格结果（供订阅内容测试用）。"""
    store = env["store"]
    account_id = store.add_account("账号1", "uid-fake", "us******@example.com", "net", False)
    store.add_proxy(account_id, "client-001", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    store.update_proxy("client-001", status="qualified", ip=FAKE_IP)
    store.add_result("client-001", account_id, FAKE_IP, "美国", "US", "California",
                     "Los Angeles", "AT&T Internet", "AT&T Corp.", "AS7018",
                     120.0, 90, {"ipapi": {"status": "pass"}}, "aaaaaaa0000001")


# ---------- 密码哈希 ----------

def test_password_hash_and_verify():
    hashed = security.hash_password("fake-password-123")
    assert hashed.startswith("pbkdf2_sha256$600000$")
    assert security.verify_password("fake-password-123", hashed) is True
    assert security.verify_password("wrong-password", hashed) is False
    assert security.verify_password("fake-password-123", "not-a-hash") is False


# ---------- 首次设置 ----------

def test_setup_flow_sets_password(server_env):
    client = _server_client(server_env)
    # 未设密码：首页跳设置页；/api/me 显示未设置。
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/setup"
    assert client.get("/api/me").json() == {
        "server_mode": True, "password_set": False, "authenticated": False,
    }
    # 设置链接：有效 token 能打开设置页。
    token = security.create_setup_token()
    assert client.get(f"/setup?token={token}").status_code == 200
    # 设密码：token 一次性，用过即作废。
    assert client.post("/api/setup", json={"token": token, "password": PASSWORD}).status_code == 200
    assert server_env["store"].has_password() is True
    assert client.post("/api/setup", json={"token": token, "password": PASSWORD}).status_code == 400
    # 已设密码后 /setup 跳回首页。
    assert client.get("/setup", follow_redirects=False).status_code == 303


def test_setup_token_invalid_and_expired(server_env):
    client = _server_client(server_env)
    assert client.get("/setup?token=nope").status_code == 404
    assert client.post("/api/setup", json={"token": "nope", "password": PASSWORD}).status_code == 400
    expired = security.create_setup_token(ttl_seconds=-1)
    assert client.get(f"/setup?token={expired}").status_code == 404
    assert client.post("/api/setup", json={"token": expired, "password": PASSWORD}).status_code == 400
    token = security.create_setup_token()
    assert client.post("/api/setup", json={"token": token, "password": "short"}).status_code == 400


# ---------- 登录、锁定、会话 ----------

def test_login_logout_and_session(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    # 未登录：首页是登录页，接口 401。
    assert client.get("/").status_code == 200
    assert "登录密码" in client.get("/").text
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/accounts").status_code == 401
    # 错密码 401。
    assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
    # 登录成功：Cookie 带 HttpOnly/Secure/SameSite=Strict；带 Cookie 能调接口。
    cookie = _login_cookie(client)
    assert client.get("/api/status", headers=_auth_headers(cookie)).status_code == 200
    assert client.get("/api/me", headers=_auth_headers(cookie)).json()["authenticated"] is True
    # 登出后 Cookie 失效。
    assert client.post("/api/logout", headers=_auth_headers(cookie)).status_code == 200
    assert client.get("/api/status", headers=_auth_headers(cookie)).status_code == 401


def test_login_lockout_after_five_failures(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    for _ in range(5):
        assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
    # 第 6 次即使密码正确也被锁定。
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 429
    # 锁定窗口过去后（把尝试记录时间改到 16 分钟前）又能登录。
    store._execute(
        "UPDATE login_attempts SET created_at = ?", (time.time() - 16 * 60,)
    )
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200


def test_login_lockout_is_global_across_ips(server_env):
    """全局锁定：换 IP（X-Forwarded-For 换值）也照样锁定，伪造来源绕不过。"""
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    # 3 次错密码来自 203.0.113.1，2 次来自 203.0.113.2，合计 5 次。
    for _ in range(3):
        assert client.post("/api/login", json={"password": "wrong"},
                           headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 401
    for _ in range(2):
        assert client.post("/api/login", json={"password": "wrong"},
                           headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 401
    # 换第三个来源、用正确密码也被锁定。
    assert client.post("/api/login", json={"password": PASSWORD},
                       headers={"X-Forwarded-For": "203.0.113.3"}).status_code == 429


def test_expired_session_is_rejected(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    token = security.new_session_token()
    store.create_session(security.hash_token(token), time.time() - 10)
    assert client.get("/api/status", headers={"Cookie": f"urf_session={token}"}).status_code == 401


def test_change_password(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie1 = _login_cookie(client)
    cookie2 = _login_cookie(client)
    # 当前密码错了改不了。
    assert client.post("/api/change-password", headers=_auth_headers(cookie1),
                       json={"current_password": "wrong", "new_password": "fake-new-pass-456"}).status_code == 401
    # 改密码成功：其他会话失效，当前会话仍有效；旧密码失效，新密码能登录。
    assert client.post("/api/change-password", headers=_auth_headers(cookie1),
                       json={"current_password": PASSWORD, "new_password": "fake-new-pass-456"}).status_code == 200
    assert client.get("/api/status", headers=_auth_headers(cookie2)).status_code == 401
    assert client.get("/api/status", headers=_auth_headers(cookie1)).status_code == 200
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 401
    assert client.post("/api/login", json={"password": "fake-new-pass-456"}).status_code == 200


def test_sse_requires_login_in_server_mode(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    assert client.get("/api/logs/stream").status_code == 401
    cookie = _login_cookie(client)
    with client.stream("GET", "/api/logs/stream", headers=_auth_headers(cookie)) as resp:
        assert resp.status_code == 200
        lines = []
        for line in resp.iter_lines():
            lines.append(line)
            if len(lines) >= 1:
                break
        assert lines, "SSE 应该至少返回一行（心跳或历史日志）"


def test_exit_rejected_in_server_mode(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie = _login_cookie(client)
    assert client.post("/api/exit", headers=_auth_headers(cookie)).status_code == 400


# ---------- 订阅 ----------

def test_subscription_create_revoke_and_anonymous_access(server_env, fake_token_lookup):
    _seed_result(server_env)
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie = _login_cookie(client)
    headers = _auth_headers(cookie)
    created = client.post("/api/subscriptions", headers=headers,
                          json={"name": "测试订阅", "format": "yaml"}).json()
    sub = created["subscription"]
    assert sub["format"] == "yaml"
    # 订阅地址走 8443 funnel → 18790；取不到公开主机名时回退 127.0.0.1:18790。
    assert sub["url"].startswith("http://127.0.0.1:18790/s/")
    assert len(sub["id"]) >= 32
    # 匿名访问订阅地址：不需要登录。
    resp = client.get(f"/s/{sub['id']}")
    assert resp.status_code == 200
    assert "proxies:" in resp.text
    assert FAKE_HOST in resp.text
    # 作废后匿名访问 404；列表里标记已作废。
    assert client.post(f"/api/subscriptions/{sub['id']}/revoke", headers=headers).status_code == 200
    assert client.get(f"/s/{sub['id']}").status_code == 404
    listed = client.get("/api/subscriptions", headers=headers).json()
    assert [s for s in listed if s["id"] == sub["id"]][0]["revoked"] is True


def test_subscription_base64_format(server_env, fake_token_lookup):
    _seed_result(server_env)
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie = _login_cookie(client)
    headers = _auth_headers(cookie)
    created = client.post("/api/subscriptions", headers=headers,
                          json={"name": "小火箭", "format": "base64"}).json()
    sub_id = created["subscription"]["id"]
    resp = client.get(f"/s/{sub_id}")
    assert resp.status_code == 200
    decoded = base64.b64decode(resp.text).decode("utf-8")
    # 名字是 URL 编码的：UR-<美国 URL 编码>-AT%26TInternet-203.0.113.45
    assert decoded.startswith(f"http://{FAKE_TOKEN}:x@{FAKE_HOST}:7001#UR-")
    assert "AT%26TInternet-203.0.113.45" in decoded
    import urllib.parse

    fragment = decoded.split("#", 1)[1]
    assert urllib.parse.unquote(fragment).startswith("UR-")
    assert "203.0.113.45" in urllib.parse.unquote(fragment)


def test_subscription_survives_restart(server_env, fake_token_lookup):
    _seed_result(server_env)
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie = _login_cookie(client)
    headers = _auth_headers(cookie)
    sub = client.get("/api/subscription", headers=headers).json()
    assert client.get(f"/s/{sub['id']}").status_code == 200
    # 模拟重启：关掉旧 Store，用同一数据库文件重建应用。
    store.close()
    store2 = Store(db_path=server_env["tmp"] / "test.db")
    engine2 = Engine(store2)
    app2 = build_app(store2, engine2, server_mode=True)
    client2 = TestClient(app2, base_url="http://127.0.0.1:18789")
    assert client2.get(f"/s/{sub['id']}").status_code == 200
    store2.close()


def test_subscription_public_url(server_env, monkeypatch):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie = _login_cookie(client)
    headers = _auth_headers(cookie)
    monkeypatch.setattr(config, "PUBLIC_URL", "https://vps-01.tail-abc123.ts.net")
    sub = client.get("/api/subscription", headers=headers).json()
    assert sub["url"].startswith("https://vps-01.tail-abc123.ts.net:8443/s/")
    monkeypatch.setattr(config, "PUBLIC_URL", "")
    assert config.public_base_url() == "http://127.0.0.1:18789"


def test_default_subscription_migrates_old_setting(server_env):
    store = server_env["store"]
    store.set_setting("subscription_id", "old-fake-sub-id-1234567890")
    sub = store.get_or_create_default_subscription()
    assert sub["id"] == "old-fake-sub-id-1234567890"
    assert store.get_subscription("old-fake-sub-id-1234567890") is not None


# ---------- 主密钥加密 ----------

@pytest.mark.skipif(sys.platform == "win32", reason="Windows 不支持 Unix 文件权限位（0600）")
def test_master_key_encryption_roundtrip(server_env, tmp_path):
    key_path = security.ensure_master_key()
    assert key_path.exists()
    mode = stat.S_IMODE(os.stat(key_path).st_mode)
    assert mode == 0o600
    encrypted = security.encrypt_with_master_key("urn_fake_key_123")
    assert encrypted != "urn_fake_key_123"
    assert security.decrypt_with_master_key(encrypted) == "urn_fake_key_123"
    # API Key 走加密文件存储（服务器模式不碰密钥环）。
    security.store_secret("account:1:api_key", "urn_fake_key_123")
    assert security.get_secret("account:1:api_key") == "urn_fake_key_123"
    raw = (server_env["tmp"] / "secrets.enc").read_bytes()
    assert b"urn_fake_key_123" not in raw


# ---------- 本地模式回归 ----------

def test_local_mode_still_works(server_env):
    store = server_env["store"]
    app = build_app(store, server_env["engine"], server_mode=False)
    client = TestClient(app, base_url="http://127.0.0.1:18789")
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"X-URF-Token": config.API_TOKEN}).status_code == 200
    cfg = client.get("/api/config", headers={"X-URF-Token": config.API_TOKEN}).json()
    assert cfg["server_mode"] is False
    assert "subscription_warning" not in cfg
    assert "VPS" not in cfg["latency_note"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 没有 /proc 和 resource，取不到内存占用")
def test_server_config_has_no_update_warning(server_env):
    store = server_env["store"]
    store.set_password_hash(security.hash_password(PASSWORD))
    client = _server_client(server_env)
    cookie = _login_cookie(client)
    cfg = client.get("/api/config", headers=_auth_headers(cookie)).json()
    assert cfg["server_mode"] is True
    assert "subscription_warning" not in cfg
    assert "VPS 到家宽出口" in cfg["latency_note"]
    status = client.get("/api/status", headers=_auth_headers(cookie)).json()
    assert status["server_mode"] is True
    assert status["memory_mb"] is not None
