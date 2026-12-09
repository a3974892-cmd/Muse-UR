"""18790 上的 /app/ 手机页面：静态托管、与 /agent/ 同源，不暴露 /api/。"""
from fastapi.testclient import TestClient

from app.api import build_agent_app
from app.engine import Engine
from app.store import Store


def _client(tmp_path, with_page=True):
    web = tmp_path / "web-app"
    web.mkdir()
    if with_page:
        (web / "index.html").write_text("<!doctype html><title>URFilter</title>", encoding="utf-8")
        (web / "app.js").write_text("console.log(1)", encoding="utf-8")
    store = Store(db_path=tmp_path / "t.db")
    app = build_agent_app(store, Engine(store), web_app_dir=web)
    return TestClient(app, base_url="http://127.0.0.1:18790"), store


def test_app_page_served(tmp_path):
    c, store = _client(tmp_path)
    try:
        r = c.get("/app/")
        assert r.status_code == 200
        assert "URFilter" in r.text
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert c.get("/app/app.js").status_code == 200
        r = c.get("/app", follow_redirects=False)
        assert r.status_code == 308 and r.headers["location"] == "/app/"
    finally:
        store.close()


def test_app_does_not_expose_admin(tmp_path):
    c, store = _client(tmp_path)
    try:
        assert c.get("/api/me").status_code == 404
        assert c.get("/").status_code == 404
        assert c.get("/login").status_code == 404
        assert c.get("/app/../app/api.py").status_code == 404
        # Agent 接口仍然要令牌
        assert c.get("/agent/options").status_code == 401
    finally:
        store.close()


def test_no_page_dir_means_no_app_route(tmp_path):
    c, store = _client(tmp_path, with_page=False)
    try:
        assert c.get("/app/").status_code == 404
    finally:
        store.close()
