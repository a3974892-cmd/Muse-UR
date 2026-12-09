"""建代理失败的错误处理测试（全部假数据，不联网）。

覆盖一.1：/network/auth-client 被拒时返回 HTTP 200，原因在响应体
error.message 里——_request 必须对所有响应检查 error 字段。
覆盖一.2：返回了 client_id 但缺其他必要字段时，先调 remove-client
删掉残留代理再报错；删除失败也要报错，不能静默吞掉。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.urclient import URClient, URNetworkError  # noqa: E402


class _StubResponse:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data


class _StubHTTPClient:
    """假 httpx.Client：request() 永远返回预设的响应。"""

    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def request(self, *args, **kwargs):
        return self._response


def _patch_httpx(monkeypatch, status_code, data):
    monkeypatch.setattr(
        "app.urclient.httpx.Client",
        lambda *args, **kwargs: _StubHTTPClient(_StubResponse(status_code, data)),
    )


def test_error_in_http200_body_raises_slot_full(monkeypatch):
    """HTTP 200 但 error.message 说槽位满：必须抛 slot_full。"""
    _patch_httpx(monkeypatch, 200, {
        "error": {"message": "Your plan's limit of 1 active proxy is reached"}})
    with pytest.raises(URNetworkError) as excinfo:
        URClient("urn_fake_key").get_proxies()
    assert excinfo.value.kind == "slot_full"
    assert "1 active proxy" in excinfo.value.message


def test_error_in_http200_body_rate_limit(monkeypatch):
    _patch_httpx(monkeypatch, 200, {
        "error": {"message": "You can only create 2 new proxies a minute"}})
    with pytest.raises(URNetworkError) as excinfo:
        URClient("urn_fake_key").get_proxies()
    assert excinfo.value.kind == "rate_limit"


def test_error_as_plain_string(monkeypatch):
    """error 字段是字符串时直接用它的内容。"""
    _patch_httpx(monkeypatch, 200, {"error": "some service error"})
    with pytest.raises(URNetworkError) as excinfo:
        URClient("urn_fake_key").get_proxies()
    assert excinfo.value.message == "some service error"


def test_success_without_error_field_unchanged(monkeypatch):
    """没有 error 字段的成功响应照常解析，不被误伤。"""
    _patch_httpx(monkeypatch, 200, {
        "clients": [], "plan": {"pro": False}, "proxy_config_result": {}})
    result = URClient("urn_fake_key").get_proxies()
    assert result == {"clients": [], "proxies": [], "plan_pro": False, "plan": {"pro": False}}


def test_error_field_null_is_success(monkeypatch):
    """error 为 null 时按成功处理。"""
    _patch_httpx(monkeypatch, 200, {"clients": [], "plan": {}, "error": None})
    result = URClient("urn_fake_key").get_proxies()
    assert result["proxies"] == []


def test_create_proxy_missing_fields_removes_orphan(monkeypatch):
    """返回了 client_id 但缺 proxy_host 等字段：先删残留代理再报错。"""
    client = URClient("urn_fake_key")
    removed = []
    monkeypatch.setattr(client, "_request", lambda *a, **k: {
        "client_id": "client-orphan-001",
        "proxy_config_result": {}})
    monkeypatch.setattr(client, "remove_client", lambda cid: removed.append(cid))
    with pytest.raises(URNetworkError) as excinfo:
        client.create_proxy(location_id="loc-us")
    assert "缺少必要字段" in excinfo.value.message
    assert removed == ["client-orphan-001"]


def test_create_proxy_orphan_removal_failure_reported(monkeypatch):
    """残留代理删不掉时，报错里要说明清理失败，不能静默吞掉。"""
    client = URClient("urn_fake_key")
    monkeypatch.setattr(client, "_request", lambda *a, **k: {
        "client_id": "client-orphan-002",
        "proxy_config_result": {}})

    def _fail_remove(cid):
        raise URNetworkError("remove failed", kind="api")

    monkeypatch.setattr(client, "remove_client", _fail_remove)
    with pytest.raises(URNetworkError) as excinfo:
        client.create_proxy(location_id="loc-us")
    assert "缺少必要字段" in excinfo.value.message
    assert "清理残留代理失败" in excinfo.value.message


def test_create_proxy_success_unchanged(monkeypatch):
    """字段齐全时正常返回，不多删代理。"""
    client = URClient("urn_fake_key")
    removed = []
    monkeypatch.setattr(client, "_request", lambda *a, **k: {
        "client_id": "client-ok-001",
        "proxy_config_result": {
            "proxy_host": "203.0.113.10", "http_proxy_port": 7001,
            "auth_token": "urn_fake_token"}})
    monkeypatch.setattr(client, "remove_client", lambda cid: removed.append(cid))
    created = client.create_proxy(location_id="loc-us")
    assert created["client_id"] == "client-ok-001"
    assert created["proxy_host"] == "203.0.113.10"
    assert removed == []
