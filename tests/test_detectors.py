"""检测网站解析测试：只用假数据（TEST-NET 网段 203.0.113.x），不联网。

脱敏规则：样本里不出现真实 IP、token、邮箱；token 写 urn_fake_...，
邮箱写 user@example.com。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app import detectors  # noqa: E402
from app.detectors import (  # noqa: E402
    _extract_line_block,
    _looks_like_captcha,
    check_ipapi,
    check_ping0,
    check_proxycheck,
    check_scamalytics,
    evaluate,
    max_risk_score,
)

FAKE_IP = "203.0.113.45"


class FakeResponse:
    def __init__(self, text="", json_data=None, status_code=200):
        self.text = text
        self._json = json_data
        self.status_code = status_code

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeClient:
    """替代 httpx.Client：按 URL 返回录制的假响应。"""

    responses = {}

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, **kwargs):
        for prefix, resp in FakeClient.responses.items():
            if url.startswith(prefix):
                return resp
        return FakeResponse(status_code=404, text="not found")


def _patch_httpx(monkeypatch, mapping):
    FakeClient.responses = mapping
    monkeypatch.setattr(httpx, "Client", FakeClient)


def test_ipapi_ok(monkeypatch):
    _patch_httpx(monkeypatch, {
        "http://ip-api.com/": FakeResponse(json_data={
            "status": "success", "countryCode": "US", "regionName": "California",
            "city": "Los Angeles", "isp": "AT&T Internet", "org": "AT&T Corp.",
            "as": "AS7018 AT&T Services, Inc.", "hosting": False,
            "proxy": False, "mobile": False,
        }),
    })
    result = check_ipapi(FAKE_IP)
    assert result["status"] == "ok"
    assert result["country_code"] == "US"
    assert result["isp"] == "AT&T Internet"
    assert result["hosting"] is False


def test_ipapi_fail_status(monkeypatch):
    _patch_httpx(monkeypatch, {
        "http://ip-api.com/": FakeResponse(json_data={"status": "fail", "message": "reserved range"}),
    })
    result = check_ipapi(FAKE_IP)
    assert result["status"] == "error"


def test_scamalytics_parses_score_and_blacklist(monkeypatch):
    html = """
    <html><body>
    <p>Fraud Score: 85</p>
    <table>
    <tr><th>Firehol</th><td><div class="risk yes">Yes</div></td></tr>
    <tr><th>Server</th><td><div class="risk yes">Yes</div></td></tr>
    <tr><th>Spamhaus</th><td><div class="risk no">No</div></td></tr>
    </table></body></html>
    """
    _patch_httpx(monkeypatch, {"https://scamalytics.com/": FakeResponse(text=html)})
    result = check_scamalytics(FAKE_IP)
    assert result["status"] == "ok"
    assert result["fraud_score"] == 85
    assert "Firehol" in result["blacklist_hits"]
    assert "Spamhaus" not in result["blacklist_hits"]
    assert result["is_server"] is True


def test_scamalytics_no_score(monkeypatch):
    _patch_httpx(monkeypatch, {
        "https://scamalytics.com/": FakeResponse(text="<html><body>no score here</body></html>"),
    })
    result = check_scamalytics(FAKE_IP)
    assert result["status"] == "ok"
    assert result["fraud_score"] is None
    assert result["blacklist_hits"] == []


def test_proxycheck_parses(monkeypatch):
    _patch_httpx(monkeypatch, {
        "https://proxycheck.io/": FakeResponse(json_data={
            FAKE_IP: {"proxy": "yes", "type": "Hosting", "risk": 90, "asn": "AS12345"},
        }),
    })
    result = check_proxycheck(FAKE_IP)
    assert result["status"] == "ok"
    assert result["proxy"] == "yes"
    assert result["type"] == "Hosting"
    assert result["risk"] == 90
    assert result["is_residential"] is False


def test_proxycheck_residential_type(monkeypatch):
    _patch_httpx(monkeypatch, {
        "https://proxycheck.io/": FakeResponse(json_data={
            FAKE_IP: {"proxy": "no", "type": "Residential", "risk": 5, "asn": "AS7018"},
        }),
    })
    result = check_proxycheck(FAKE_IP)
    assert result["is_residential"] is True


def test_ping0_parses_blocks(monkeypatch):
    html = """
    <html><body>
    <div id="line-iptype">住宅 IP</div>
    <div id="line-nativeip">原生 IP</div>
    <div id="riskcurrent">风险值 12</div>
    </body></html>
    """
    _patch_httpx(monkeypatch, {"https://ping0.cc/": FakeResponse(text=html)})
    result = check_ping0(FAKE_IP)
    assert result["status"] == "ok"
    assert result["is_residential"] is True
    assert result["is_native"] is True
    assert result["risk"] == 12


def test_ping0_captcha_is_unknown(monkeypatch):
    html = "<html><body>Please verify you are human Turnstile challenge</body></html>"
    _patch_httpx(monkeypatch, {"https://ping0.cc/": FakeResponse(text=html)})
    result = check_ping0(FAKE_IP)
    assert result["status"] == "unknown"


def test_looks_like_captcha_markers():
    assert _looks_like_captcha("something captcha here") is True
    assert _looks_like_captcha("阿里云验证") is True
    assert _looks_like_captcha("normal page content") is False


def test_extract_line_block():
    html = '<div id="line-iptype"><span>住宅 IP</span></div>'
    assert _extract_line_block(html, "line-iptype") == "住宅 IP"
    assert _extract_line_block(html, "line-missing") is None


def test_max_risk_score():
    checks = {
        "ippure": {"status": "ok", "fraud_score": 5},
        "scamalytics": {"status": "ok", "fraud_score": 25},
        "proxycheck": {"status": "ok", "risk": 10},
        "ping0": {"status": "unknown"},
    }
    assert max_risk_score(checks) == 25
    assert max_risk_score({}) == 0


def _good_checks():
    return {
        "ipapi": {"status": "ok", "hosting": False, "proxy": False, "country_code": "US"},
        "ippure": {"status": "ok", "fraud_score": 5, "is_residential": True, "is_broadcast": False},
        "scamalytics": {"status": "ok", "fraud_score": 10, "blacklist_hits": [], "is_server": False},
        "proxycheck": {"status": "ok", "proxy": "no", "type": "Residential", "risk": 5,
                       "is_residential": True},
        "ping0": {"status": "ok", "is_residential": True, "is_native": True, "risk": 5},
    }


def test_evaluate_passes_good_ip():
    criteria = {"require_residential": True, "require_native": True,
                "require_clean_blacklist": True, "require_not_proxy": True,
                "fraud_max": 25, "latency_max_ms": 3000, "latency_ms": 120}
    passed, failures = evaluate(_good_checks(), criteria)
    assert passed is True
    assert failures == []


def test_evaluate_fails_datacenter():
    checks = _good_checks()
    checks["ipapi"] = {"status": "ok", "hosting": True, "proxy": False}
    passed, failures = evaluate(checks, {"require_residential": True})
    assert passed is False
    assert any("机房" in f for f in failures)


def test_evaluate_fails_blacklist():
    checks = _good_checks()
    checks["scamalytics"] = {"status": "ok", "fraud_score": 90,
                             "blacklist_hits": ["Spamhaus"], "is_server": False}
    passed, failures = evaluate(checks, {"require_clean_blacklist": True})
    assert passed is False
    assert any("黑名单" in f for f in failures)


def test_evaluate_fails_fraud_max():
    checks = _good_checks()
    checks["scamalytics"] = {"status": "ok", "fraud_score": 80,
                             "blacklist_hits": [], "is_server": False}
    passed, failures = evaluate(checks, {"fraud_max": 25})
    assert passed is False
    assert any("纯净度" in f for f in failures)


def test_evaluate_skips_failed_site():
    # 查询失败的网站只跳过，不判失败。
    checks = _good_checks()
    checks["scamalytics"] = {"status": "error", "error": "timeout"}
    checks["ping0"] = {"status": "unknown", "error": "captcha"}
    criteria = {"require_residential": True, "require_clean_blacklist": True, "fraud_max": 25}
    passed, failures = evaluate(checks, criteria)
    assert passed is True


def test_evaluate_fails_latency():
    passed, failures = evaluate(_good_checks(), {"latency_max_ms": 100, "latency_ms": 500})
    assert passed is False
    assert any("延迟" in f for f in failures)


def test_detectors_metadata():
    ids = {d["id"] for d in detectors.DETECTORS}
    assert {"ipapi", "ippure", "scamalytics", "proxycheck", "ping0"} <= ids
    ipapi = next(d for d in detectors.DETECTORS if d["id"] == "ipapi")
    assert ipapi["required"] is True
