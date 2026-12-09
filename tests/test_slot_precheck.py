"""槽位预检测试（全部假数据，不联网）。

覆盖一.4：开始筛选前按 /network/proxies 的实际代理数检查槽位（含其他
工具建的代理，不只看本工具数据库）。槽位已满直接提示“账号 X 的槽位
已被占用”（黄色警告），不要空跑（不创建、不枚举候选）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.engine import Engine  # noqa: E402
from app.store import Store  # noqa: E402
from test_engine_fake import (  # noqa: E402
    FakeClient, _base_config, _good_detectors, _good_probe, _provider,
    _wait_until,
)


class FullSlotClient(FakeClient):
    """假客户端：服务端已有代理占满槽位（可指定填满数量，默认 1 个）。"""

    def __init__(self, *args, fill=1, **kwargs):
        super().__init__(*args, **kwargs)
        self.fill = fill
        self.find_calls = 0

    def get_proxies(self):
        others = [{"client_id": f"other-tool-{i:03d}",
                   "proxy_client": {"host": "203.0.113.99"}}
                  for i in range(self.fill)]
        return {"clients": others, "proxies": others,
                "plan_pro": self.plan_pro, "plan": {}}

    def find_providers(self, location_id, exclude_client_ids=None, count=200):
        self.find_calls += 1
        return super().find_providers(location_id, exclude_client_ids)


def _make_engine_with_clients(tmp_path, monkeypatch, clients, plan_pro=False):
    store = Store(db_path=tmp_path / "test.db")
    for i in range(len(clients)):
        store.add_account(f"账号{i + 1}", f"uid-fake-{i}", "us******@example.com",
                          "fake-net", plan_pro)
    monkeypatch.setattr("app.security.get_secret", lambda name: "urn_fake_testkey")
    calls = {"index": 0}

    def factory(api_key):
        idx = calls["index"] % len(clients)
        calls["index"] += 1
        return clients[idx]

    engine = Engine(store, client_factory=factory,
                    probe_fn=_good_probe, detector_fns=_good_detectors())
    return engine, store


def test_slot_full_prompts_directly_without_empty_run(tmp_path, monkeypatch):
    """唯一账号槽满：直接提示，不创建、不枚举、不尝试。"""
    full = FullSlotClient(providers=[_provider("aaaaaaa0000001")], plan_pro=False)
    engine, _store = _make_engine_with_clients(tmp_path, monkeypatch, [full])
    engine.start(_base_config(confirm_wait_sec=0))
    assert _wait_until(lambda: not engine.running, timeout=10)
    assert full.created == []
    assert full.find_calls == 0
    assert engine.stats["attempts"] == 0
    msgs = " ".join(e.get("msg", "") for e in engine.recent_logs())
    assert "账号1 的槽位已被占用" in msgs
    assert "请先删除已有代理" not in msgs
    slot_entries = [e for e in engine.recent_logs()
                    if "槽位已被占用" in e.get("msg", "")]
    assert slot_entries and all(e.get("level") == "warn" for e in slot_entries)


def test_slot_full_account_skipped_others_run(tmp_path, monkeypatch):
    """两个账号、一个槽满：槽满账号不参与，空槽账号正常跑出合格结果。
    用 Pro 账号（20 槽）：满的那个返回 20 个已有代理，空的那个合格 1 个
    后槽位未满，不会触发槽满提示挂起。"""
    full = FullSlotClient(providers=[_provider("aaaaaaa0000001")], plan_pro=True, fill=20)
    free = FakeClient(providers=[_provider("aaaaaaa0000001")], plan_pro=True)
    engine, _store = _make_engine_with_clients(tmp_path, monkeypatch, [full, free],
                                               plan_pro=True)
    engine.start(_base_config(confirm_wait_sec=0))
    assert _wait_until(lambda: not engine.running, timeout=10)
    assert full.created == []
    assert len(free.created) == 1
    assert engine.stats["qualified"] == 1
    msgs = " ".join(e.get("msg", "") for e in engine.recent_logs())
    assert "账号1 的槽位已被占用" in msgs
