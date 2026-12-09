"""导出格式测试：只用假数据（TEST-NET 网段 203.0.113.x，token 写 urn_fake_...）。"""
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import exporters  # noqa: E402


def _fake_result(ip="203.0.113.45"):
    return {
        "id": 1,
        "ip": ip,
        "country": "US",
        "country_code": "US",
        "region": "California",
        "city": "Los Angeles",
        "isp": "AT&T Internet",
        "org": "AT&T Corp.",
        "asn": "AS7018",
        "latency_ms": 120.0,
        "score": 90,
        "provider_client_id": "abcdef0123456789",
        "proxy": {
            "host": "203.0.113.10",
            "http_port": 7001,
            "https_port": 7002,
            "auth_token": "urn_fake_token_abc123",
            "token": "urn_fake_token_abc123",
        },
    }


def test_plain_format():
    text = exporters.format_plain(_fake_result())
    assert text == "203.0.113.10:7001:urn_fake_token_abc123:x"


def test_userpass_format():
    text = exporters.format_userpass_url(_fake_result())
    assert text == "urn_fake_token_abc123:x@203.0.113.10:7001"


def test_http_url_format():
    text = exporters.format_http_url(_fake_result())
    assert text == "http://urn_fake_token_abc123:x@203.0.113.10:7001"


def test_v2rayn_roundtrip():
    link = exporters.format_v2rayn(_fake_result())
    assert link.startswith("http://")
    encoded = link.split("http://")[1].split("#")[0]
    padded = encoded + "=" * (-len(encoded) % 4)
    decoded = base64.urlsafe_b64decode(padded).decode("utf-8")
    assert decoded == "urn_fake_token_abc123:x@203.0.113.10:7001"


def test_clash_node_has_tls_false():
    # Clash 节点必须写 tls: false（7xxx 是明文 HTTP 端口）。
    node = exporters.format_clash_node(_fake_result())
    assert "type: http" in node
    assert "tls: false" in node
    assert "203.0.113.10" in node
    assert "7001" in node


def test_clash_party_override_structure():
    text = exporters.format_clash_party_override([_fake_result(), _fake_result("203.0.113.46")])
    assert text.startswith("+proxies:")
    assert "+proxy-groups:" in text
    assert "+rules:" in text
    assert text.count("tls: false") == 2


def test_singbox_json_valid():
    data = json.loads(exporters.format_singbox(_fake_result()))
    assert data["type"] == "http"
    assert data["server"] == "203.0.113.10"
    assert data["server_port"] == 7001
    assert data["username"] == "urn_fake_token_abc123"


def test_surge_format():
    text = exporters.format_surge(_fake_result())
    assert text.startswith("UR-US-")
    assert "= http, 203.0.113.10, 7001" in text


def test_loon_format():
    text = exporters.format_loon(_fake_result())
    assert "= http, 203.0.113.10, 7001, urn_fake_token_abc123, x" in text


def test_quantumultx_format():
    text = exporters.format_quantumultx(_fake_result())
    assert text.startswith("http=203.0.113.10:7001, username=urn_fake_token_abc123")


def test_xray_json_valid():
    data = json.loads(exporters.format_xray(_fake_result()))
    assert data["protocol"] == "http"
    server = data["settings"]["servers"][0]
    assert server["address"] == "203.0.113.10"
    assert server["port"] == 7001


def test_curl_format():
    text = exporters.format_curl(_fake_result())
    assert text.startswith("curl -x http://urn_fake_token_abc123:x@203.0.113.10:7001 ")


def test_format_for_copy_unknown_raises():
    with pytest.raises(ValueError):
        exporters.format_for_copy(_fake_result(), "no_such_format")


def test_build_txt():
    text = exporters.build_txt([_fake_result()])
    assert "不要外传" in text
    assert "http://urn_fake_token_abc123:x@203.0.113.10:7001" in text


def test_build_yaml():
    text = exporters.build_yaml([_fake_result()])
    assert "proxies:" in text
    assert "proxy-groups:" in text
    assert "tls: false" in text


def test_build_v2ray_subscription_roundtrip():
    encoded = exporters.build_v2ray_subscription([_fake_result()])
    decoded = base64.b64decode(encoded).decode("utf-8")
    assert decoded.startswith("http://")
    assert "203.0.113.10" in base64.urlsafe_b64decode(
        decoded.split("http://")[1].split("#")[0] + "=="
    ).decode("utf-8")


def test_masked_summary_hides_token():
    summary = exporters.masked_summary(_fake_result())
    assert "urn_fake_token_abc123" not in summary
    assert "203.0.113.45" in summary
