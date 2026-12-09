"""手机页面添加账号（POST /agent/accounts）：只收授权码，不返回任何密钥，单独限流。"""
import json

import pytest
from fastapi.testclient import TestClient

from app import accounts as accounts_module
from app import config, security
from app.agent import hash_agent_token, new_agent_token_value
from app.api import build_agent_app
from app.engine import Engine
from app.store import Store

SECRET_KEY = "urn_fake_SECRET_key_should_never_leak"


class FakeURClient:
    codes = []

    def __init__(self, api_key=None):
        self.api_key = api_key

    @staticmethod
    def code_login(auth_code):
        FakeURClient.codes.append(auth_code)
        if auth_code == "bad":
            raise ValueError("授权码无效或已过期")
        return "fake.jwt.SECRET"

    @staticmethod
    def create_api_key(jwt, name="URFilter"):
        return SECRET_KEY

    def get_user(self):
        return {"user_id": "u1", "email": "someone@example.com", "network_name": "n"}

    def get_proxies(self):
        return {"clients": [], "proxies": [], "plan_pro": False, "plan": {}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    FakeURClient.codes = []
    saved = {}
    monkeypatch.setattr(accounts_module, "URClient", FakeURClient)
    monkeypatch.setattr(security, "store_secret", lambda name, value: saved.__setitem__(name, value))
    monkeypatch.setattr(config, "MAX_ACCOUNTS", 3)
    store = Store(db_path=tmp_path / "t.db")
    token = new_agent_token_value()
    store.create_agent_token(hash_agent_token(token))
    app = build_agent_app(store, Engine(store), web_app_dir=tmp_path / "none")
    c = TestClient(app, base_url="http://127.0.0.1:18790")
    yield {"client": c, "token": token, "saved": saved, "store": store}
    store.close()


def _post(env, body, ip="198.51.100.7", token=True):
    headers = {"x-forwarded-for": ip}
    if token:
        headers["authorization"] = "Bearer " + env["token"]
    return env["client"].post("/agent/accounts", json=body, headers=headers)


def test_add_by_code_never_returns_secrets(env):
    r = _post(env, {"auth_code": "123456"})
    assert r.status_code == 200, r.text
    text = json.dumps(r.json(), ensure_ascii=False)
    assert SECRET_KEY not in text and "SECRET" not in text and "jwt" not in text.lower()
    assert r.json()["account"]["label"] == "账号1"
    assert r.json()["account"]["masked_email"].startswith("so******")
    # API Key 已在服务端保存（加密存储由 security 负责）
    assert SECRET_KEY in env["saved"].values()


def test_requires_token(env):
    assert _post(env, {"auth_code": "123456"}, token=False).status_code == 401
    assert FakeURClient.codes == []


def test_api_key_mode_rejected(env):
    r = _post(env, {"api_key": "urn_x"})
    assert r.status_code == 400
    r = _post(env, {"auth_code": "1", "mode": "key"})
    assert r.status_code == 400
    assert FakeURClient.codes == []


def test_bad_code_is_400_not_lockout(env):
    assert _post(env, {"auth_code": "bad"}).status_code == 400
    assert _post(env, {"auth_code": "123456"}).status_code == 200


def test_account_limit_applies(env, monkeypatch):
    monkeypatch.setattr(config, "MAX_ACCOUNTS", 1)
    assert _post(env, {"auth_code": "1"}).status_code == 200
    FakeURClient.codes = []
    r = _post(env, {"auth_code": "2"})
    assert r.status_code == 400 and "账号上限" in r.json()["detail"]
    assert FakeURClient.codes == []  # 超限时不去 URnetwork 换 Key


def test_second_account_notice(env):
    assert "notice" not in _post(env, {"auth_code": "1"}).json()
    assert "不建议使用太多账号" in _post(env, {"auth_code": "2"}).json()["notice"]


def test_hourly_rate_limit_per_ip(env, monkeypatch):
    monkeypatch.setattr(config, "MAX_ACCOUNTS", 100)
    for _ in range(10):
        assert _post(env, {"auth_code": "bad"}).status_code == 400
    assert _post(env, {"auth_code": "bad"}).status_code == 429
    # 其他来源不受影响
    assert _post(env, {"auth_code": "bad"}, ip="198.51.100.8").status_code == 400


def test_no_delete_endpoint(env):
    h = {"authorization": "Bearer " + env["token"]}
    assert env["client"].delete("/agent/accounts/1", headers=h).status_code in (404, 405)
