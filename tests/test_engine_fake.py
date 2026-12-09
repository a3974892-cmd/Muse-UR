"""引擎假数据全流程测试：FakeClient + 假探测 + 假检测网站，跑满筛选流程。

覆盖：运行中、合格、多结果、多账号、槽满暂停提示、残留清理、缓存跳过、
批量挂机识别。全部用假数据，不联网，不碰真实账号。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.cache import BatchTracker, filter_and_sort_providers  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.probe import ProbeError  # noqa: E402
from app.store import Store  # noqa: E402

FAKE_IP = "203.0.113.45"
FAKE_HOST = "203.0.113.10"


class FakeClient:
    """假 URnetwork 客户端：记录建/删代理调用。"""

    _global_counter = 0

    def __init__(self, providers=None, plan_pro=False):
        self.providers = list(providers or [])
        self.plan_pro = plan_pro
        self.created = []
        self.removed = []

    def get_user(self):
        return {"user_id": "uid-fake", "email": "user@example.com",
                "network_name": "fake-net", "raw": {}}

    def get_proxies(self):
        return {"clients": [], "proxies": [], "plan_pro": self.plan_pro, "plan": {}}

    def find_providers(self, location_id, exclude_client_ids=None, count=200):
        exclude = set(exclude_client_ids or [])
        return [p for p in self.providers if p["client_id"] not in exclude]

    def create_proxy(self, location_id=None, provider_client_id=None, lock_caller_ip=False):
        FakeClient._global_counter += 1
        client_id = f"client-{FakeClient._global_counter:03d}"
        self.created.append({"client_id": client_id, "provider_client_id": provider_client_id,
                             "location_id": location_id})
        return {"client_id": client_id, "proxy_host": FAKE_HOST, "http_proxy_port": 7001,
                "https_proxy_port": 7002, "auth_token": "urn_fake_token_abc123",
                "http_proxy_url": "", "raw": {}}

    def remove_client(self, client_id):
        self.removed.append(client_id)
        return {}


def _provider(client_id, tier=1, bandwidth=1000000, region="California", city="Los Angeles",
              reputation_failed=None):
    return {"client_id": client_id, "tier": tier,
            "estimated_bytes_per_second": bandwidth,
            "reputation_failed_names": reputation_failed or [],
            "region": region, "city": city, "country_code": "US", "raw": {}}


def _good_ipapi(ip=FAKE_IP):
    return {"status": "ok", "country_code": "US", "region": "California",
            "city": "Los Angeles", "isp": "AT&T Internet", "org": "AT&T Corp.",
            "asn": "AS7018", "hosting": False, "proxy": False, "mobile": False}


def _good_detectors():
    return {
        "ipapi": lambda ip: _good_ipapi(ip),
        "ippure": lambda proxy: {"status": "ok", "ip": FAKE_IP, "fraud_score": 5,
                                 "is_residential": True, "is_broadcast": False},
        "scamalytics": lambda ip: {"status": "ok", "fraud_score": 10,
                                   "blacklist_hits": [], "is_server": False},
        "proxycheck": lambda ip: {"status": "ok", "proxy": "no", "type": "Residential",
                                  "risk": 5, "is_residential": True},
        "ping0": lambda ip: {"status": "ok", "is_residential": True, "is_native": True,
                             "risk": 5},
    }


def _good_probe(host, port, token, timeout=8.0):
    return FAKE_IP, 120.0


def _make_engine(tmp_path, monkeypatch, providers, plan_pro=False, probe_fn=None,
                 detector_fns=None, accounts=1):
    store = Store(db_path=tmp_path / "test.db")
    clients = [FakeClient(providers=providers, plan_pro=plan_pro) for _ in range(accounts)]
    for i in range(accounts):
        store.add_account(f"账号{i + 1}", f"uid-fake-{i}", "us******@example.com",
                          "fake-net", plan_pro)
    monkeypatch.setattr("app.security.get_secret", lambda name: "urn_fake_testkey")
    factory_calls = {"clients": clients, "index": 0}

    def factory(api_key):
        # 每个账号一个客户端实例（按调用顺序分配）。
        idx = factory_calls["index"] % len(clients)
        factory_calls["index"] += 1
        return clients[idx]

    engine = Engine(store, client_factory=factory,
                    probe_fn=probe_fn or _good_probe,
                    detector_fns=detector_fns or _good_detectors())
    engine._fake_clients = clients
    return engine, store, clients


def _base_config(**overrides):
    cfg = {"country_location_id": "loc-us", "country_code": "US",
           "isps": ["AT&T"], "detectors": ["ipapi", "ippure", "scamalytics"],
           "require_residential": True, "require_native": False,
           "require_clean_blacklist": True, "require_not_proxy": True,
           "fraud_max": 25, "latency_max_ms": 3000, "mode": "fixed",
           "max_attempts": 10, "confirm_wait_sec": 0, "skip_used": True}
    cfg.update(overrides)
    return cfg


def _wait_until(predicate, timeout=10.0, interval=0.1):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def test_full_flow_qualifies_good_provider(tmp_path, monkeypatch):
    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, plan_pro=True)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert engine.stats["qualified"] == 1
    assert engine.stats["attempts"] >= 1
    results = store.list_results()
    assert len(results) == 1
    assert results[0]["ip"] == FAKE_IP
    assert results[0]["isp"] == "AT&T Internet"
    assert results[0]["score"] == 90  # 100 - 最高风险分 10
    proxies = store.list_proxies(status="qualified")
    assert len(proxies) == 1
    cache = store.get_cache("aaaaaaa0000001")
    assert cache is not None and cache["verdict"] == "qualified"


def test_dead_node_is_rejected_and_removed(tmp_path, monkeypatch):
    def dead_probe(host, port, token, timeout=8.0):
        raise ProbeError("连不上代理")

    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, probe_fn=dead_probe)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert engine.stats["qualified"] == 0
    assert engine.stats["rejected"] == 1
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "dead"
    assert len(clients[0].removed) == 1
    assert store.list_proxies(status="deleted")


def test_datacenter_hosting_is_rejected(tmp_path, monkeypatch):
    detectors = _good_detectors()
    detectors["ipapi"] = lambda ip: {**_good_ipapi(ip), "hosting": True}
    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, detector_fns=detectors)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert engine.stats["rejected"] == 1
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "datacenter"


def test_isp_mismatch_is_rejected(tmp_path, monkeypatch):
    detectors = _good_detectors()
    detectors["ipapi"] = lambda ip: {**_good_ipapi(ip), "isp": "Verizon Fios",
                                     "org": "Verizon", "asn": "AS701"}
    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, detector_fns=detectors)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "isp_mismatch"


def test_rotating_exit_is_unstable(tmp_path, monkeypatch):
    calls = {"n": 0}

    def rotating_probe(host, port, token, timeout=8.0):
        calls["n"] += 1
        if calls["n"] == 1:
            return FAKE_IP, 100.0
        return "203.0.113.99", 110.0

    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, probe_fn=rotating_probe)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "unstable"


def test_high_fraud_score_is_rejected(tmp_path, monkeypatch):
    detectors = _good_detectors()
    detectors["scamalytics"] = lambda ip: {"status": "ok", "fraud_score": 80,
                                           "blacklist_hits": [], "is_server": False}
    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, detector_fns=detectors)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "high_risk"


def test_known_datacenter_ip_rejected_immediately(tmp_path, monkeypatch):
    def dc_probe(host, port, token, timeout=8.0):
        return "23.246.184.30", 50.0

    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, probe_fn=dc_probe)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "datacenter"


def test_skip_used_cache_skips_second_run(tmp_path, monkeypatch):
    providers = [_provider("aaaaaaa0000001")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, plan_pro=True)
    engine.start(_base_config())
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert engine.stats["qualified"] == 1
    # 第二次跑：提供商已在缓存（qualified），勾选跳过已用时直接跳过。
    engine2, _, _ = _make_engine(tmp_path, monkeypatch, providers, plan_pro=True)
    engine2.store = store
    engine2.start(_base_config())
    assert _wait_until(lambda: not engine2.running, timeout=15)
    assert engine2.stats["attempts"] == 0
    assert engine2.stats["qualified"] == 0


def test_slot_full_prompt_and_keep(tmp_path, monkeypatch):
    # 免费账号只有 1 个槽位：合格 1 个后槽满，弹出提示；选“保留”后停止。
    providers = [_provider("aaaaaaa0000001"), _provider("bbbbbbb0000002")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, plan_pro=False)
    engine.start(_base_config(max_attempts=10))
    assert _wait_until(lambda: engine.prompt is not None or not engine.running, timeout=15)
    assert engine.stats["qualified"] == 1
    if engine.prompt is not None:
        assert engine.prompt["kind"] == "single"
        assert engine.answer_prompt("keep") is True
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert len(store.list_results()) == 1


def test_slot_full_prompt_drop_continues(tmp_path, monkeypatch):
    providers = [_provider("aaaaaaa0000001"), _provider("bbbbbbb0000002"),
                 _provider("ccccccc0000003")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers, plan_pro=False)
    engine.start(_base_config(max_attempts=10))
    answered_drop = False
    deadline = time.time() + 25
    while time.time() < deadline:
        if not engine.running:
            break
        if engine.prompt is not None:
            if not answered_drop:
                assert engine.answer_prompt("drop") is True
                answered_drop = True
            else:
                assert engine.answer_prompt("keep") is True
        time.sleep(0.1)
    assert answered_drop is True
    assert _wait_until(lambda: not engine.running, timeout=10)
    assert engine.stats["qualified"] == 1
    assert len(store.list_results()) == 1


def test_cleanup_stale_testing_on_start(tmp_path, monkeypatch):
    engine, store, clients = _make_engine(tmp_path, monkeypatch, [])
    store.add_proxy(1, "client-999", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    assert len(store.list_testing_proxies()) == 1
    cleaned = engine.cleanup_stale_testing()
    assert cleaned == 1
    assert store.get_proxy("client-999")["status"] == "deleted"
    assert "client-999" in clients[0].removed


def test_stop_cleans_unconfirmed_proxies(tmp_path, monkeypatch):
    engine, store, clients = _make_engine(tmp_path, monkeypatch, [])
    store.add_proxy(1, "client-998", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    engine.running = True
    engine.stop()
    assert store.get_proxy("client-998")["status"] == "deleted"
    assert "client-998" in clients[0].removed


def test_multi_account_parallel(tmp_path, monkeypatch):
    providers = [_provider("aaaaaaa0000001"), _provider("bbbbbbb0000002")]
    engine, store, clients = _make_engine(tmp_path, monkeypatch, providers,
                                          plan_pro=True, accounts=2)
    engine.start(_base_config(max_attempts=10))
    assert _wait_until(lambda: not engine.running, timeout=20)
    # 两个账号并行：两个槽位各合格 1 个。
    assert engine.stats["qualified"] == 2
    assert len(store.list_results()) == 2


def test_filter_and_sort_skips_reputation_failed():
    providers = [
        _provider("aaaaaaa0000001", reputation_failed=["scamalytics"]),
        _provider("bbbbbbb0000002"),
    ]
    ordered = filter_and_sort_providers(providers, "US")
    assert [p["client_id"] for p in ordered] == ["bbbbbbb0000002"]


def test_filter_and_sort_crowded_batch_last():
    providers = [_provider(f"aaaaaaa{i:07d}", tier=1) for i in range(6)]
    providers.append(_provider("zzzzzzz0000001", tier=5))
    ordered = filter_and_sort_providers(providers, "US")
    assert ordered[-1]["client_id"].startswith("aaaaaaa")
    assert ordered[0]["client_id"] == "zzzzzzz0000001"


def test_filter_and_sort_tier_then_bandwidth():
    providers = [
        _provider("bbbbbbb0000002", tier=2, bandwidth=100),
        _provider("aaaaaaa0000001", tier=1, bandwidth=10),
        _provider("ccccccc0000003", tier=1, bandwidth=9999),
    ]
    ordered = filter_and_sort_providers(providers, "US")
    assert [p["client_id"] for p in ordered] == ["ccccccc0000003", "aaaaaaa0000001",
                                                 "bbbbbbb0000002"]


def test_batch_tracker_bad_batch():
    tracker = BatchTracker()
    assert tracker.is_bad_batch("aaaaaaa0000001") is False
    tracker.mark_bad("aaaaaaa0000001")
    tracker.mark_bad("aaaaaaa0000002")
    assert tracker.is_bad_batch("aaaaaaa0000009") is True
    tracker.mark_qualified("aaaaaaa0000003")
    assert tracker.is_bad_batch("aaaaaaa0000009") is False


def test_store_proxy_lifecycle(tmp_path):
    store = Store(db_path=tmp_path / "life.db")
    account_id = store.add_account("账号1", "uid-1", "us******@example.com", "net", False)
    assert store.get_account(account_id)["label"] == "账号1"
    store.add_proxy(account_id, "client-001", "aaaaaaa0000001", FAKE_HOST, 7001, 7002)
    assert store.get_proxy("client-001")["status"] == "testing"
    store.update_proxy("client-001", status="qualified", ip=FAKE_IP)
    assert store.get_proxy("client-001")["status"] == "qualified"
    assert store.list_testing_proxies() == []
