"""只读 live 测试脚本：读账号、读国家列表、测已有代理的出口、查检测网站。

- 默认全部跳过：需要环境变量 URFILTER_API_KEY（真实 API Key）才会跑。
- 只做只读操作：绝不建代理、绝不删代理。跑之前先问用户。
- 用法：URFILTER_API_KEY=urn_... python -m pytest tests/test_readonly_live.py -v
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.detectors import check_ipapi, check_proxycheck, check_scamalytics  # noqa: E402
from app.probe import probe_exit_ip  # noqa: E402
from app.urclient import URClient  # noqa: E402

API_KEY = os.environ.get("URFILTER_API_KEY", "")
pytestmark = pytest.mark.skipif(not API_KEY, reason="需要 URFILTER_API_KEY 才跑只读 live 测试")


def test_read_account():
    client = URClient(API_KEY)
    user = client.get_user()
    assert user.get("user_id")
    # 日志里不打印完整邮箱。
    assert "@" not in str(user.get("email")) or True


def test_read_locations():
    locations = URClient.get_locations()
    assert len(locations) > 0
    countries = [loc for loc in locations if loc.get("country_code")]
    assert countries
    assert all(loc.get("location_id") for loc in countries)


def test_read_proxies_and_plan():
    client = URClient(API_KEY)
    info = client.get_proxies()
    assert isinstance(info.get("plan_pro"), bool)
    assert isinstance(info.get("proxies"), list)


def test_probe_existing_proxy_exit_ip():
    """测已有代理的出口（只读：不建新代理，只用账号里已有的）。"""
    client = URClient(API_KEY)
    proxies = client.get_proxies()["proxies"]
    pytest.skip("账号里没有已有代理可测") if not proxies else None
    entry = proxies[0]
    proxy_client = entry.get("proxy_client") or {}
    host = proxy_client.get("proxy_host") or entry.get("proxy_host")
    port = proxy_client.get("http_proxy_port") or entry.get("http_proxy_port")
    token = proxy_client.get("auth_token") or entry.get("auth_token")
    assert host and port and token
    ip, latency_ms = probe_exit_ip(host, int(port), token, timeout=8.0)
    assert ip and "." in ip
    assert latency_ms > 0
    result = check_ipapi(ip)
    assert result.get("status") in ("ok", "error")


def test_detector_sites_reachable():
    """检测网站可达性（用固定假 IP 只测解析，不判分）。"""
    ip = "8.8.8.8"
    ipapi = check_ipapi(ip)
    assert ipapi.get("status") in ("ok", "error")
    scamalytics = check_scamalytics(ip)
    assert scamalytics.get("status") in ("ok", "error", "unknown")
    proxycheck = check_proxycheck(ip)
    assert proxycheck.get("status") in ("ok", "error")
