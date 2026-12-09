"""账号数量上限：URnetwork 官方不建议使用太多账号，默认最多 3 个。"""
import pytest
from fastapi.testclient import TestClient

from app import accounts as accounts_module
from app import config, security
from app.api import build_app
from app.engine import Engine
from app.store import Store


class FakeURClient:
    calls = 0

    def __init__(self, api_key=None):
        self.api_key = api_key

    @staticmethod
    def code_login(auth_code):
        FakeURClient.calls += 1
        return "fake.jwt.value"

    @staticmethod
    def create_api_key(jwt, name="URFilter"):
        FakeURClient.calls += 1
        return f"urn_fake_key_{FakeURClient.calls}"

    def get_user(self):
        return {"user_id": f"u-{self.api_key}", "email": "user@example.com", "network_name": "fake"}

    def get_proxies(self):
        return {"clients": [], "proxies": [], "plan_pro": False, "plan": {}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    FakeURClient.calls = 0
    monkeypatch.setattr(accounts_module, "URClient", FakeURClient)
    monkeypatch.setattr(security, "store_secret", lambda name, value: None)
    monkeypatch.setattr(config, "MAX_ACCOUNTS", 3)
    store = Store(db_path=tmp_path / "t.db")
    app = build_app(store, Engine(store), server_mode=False)
    c = TestClient(app, base_url="http://127.0.0.1:18789")
    c.headers.update({"x-urf-token": config.API_TOKEN})
    yield c
    store.close()


def _add(c, n):
    return c.post("/api/accounts", json={"mode": "key", "api_key": f"urn_fake_key_{n}"})


def test_first_account_has_no_notice(client):
    resp = _add(client, 1)
    assert resp.status_code == 200, resp.text
    assert "notice" not in resp.json()
    assert resp.json()["max_accounts"] == 3


def test_second_account_shows_official_notice(client):
    assert _add(client, 1).status_code == 200
    resp = _add(client, 2)
    assert resp.status_code == 200
    assert "不建议使用太多账号" in resp.json()["notice"]


def test_limit_blocks_before_calling_urnetwork(client):
    for n in range(3):
        assert _add(client, n).status_code == 200
    FakeURClient.calls = 0
    resp = client.post("/api/accounts", json={"mode": "code", "auth_code": "123456"})
    assert resp.status_code == 400
    assert "账号上限" in resp.json()["detail"]
    # 超限时不能去 URnetwork 换 Key（否则会白白生成一个 API Key）
    assert FakeURClient.calls == 0


def test_limit_is_configurable(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_ACCOUNTS", 1)
    assert _add(client, 1).status_code == 200
    assert _add(client, 2).status_code == 400


def test_conf_file_clamps_max_accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "_ENV_SET", set())
    old = config.MAX_ACCOUNTS
    try:
        (tmp_path / config.AGENT_CONFIG_FILENAME).write_text("MAX_ACCOUNTS=99\n", encoding="utf-8")
        config.load_server_config()
        assert config.MAX_ACCOUNTS == config.MAX_ACCOUNTS_HARD_LIMIT
        (tmp_path / config.AGENT_CONFIG_FILENAME).write_text("MAX_ACCOUNTS=0\n", encoding="utf-8")
        config.load_server_config()
        assert config.MAX_ACCOUNTS == 1
    finally:
        config.MAX_ACCOUNTS = old
