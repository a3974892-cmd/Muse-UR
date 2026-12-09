"""每日尝试次数限额（DAILY_ATTEMPT_LIMIT）：体验版用，按 URnetwork 账号 + 北京时间自然日计数。"""
import threading

import pytest

from app import config
from app.engine import Engine
from app.probe import ProbeError
from app.store import Store

from test_engine_fake import _base_config, _make_engine, _provider, _wait_until


@pytest.fixture
def fast(monkeypatch):
    # 测试里不要按真实的每分钟额度等待
    monkeypatch.setattr("app.engine.PLAN_PER_MINUTE", {False: 6000, True: 6000})


def _dead_probe(host, port, token, timeout=8.0):
    raise ProbeError("连不上代理")


# ---------- 存储层 ----------

def test_consume_respects_limit(tmp_path):
    s = Store(db_path=tmp_path / "t.db")
    try:
        assert [s.try_consume_daily_attempt("ur:a", "2026-12-09", 3) for _ in range(5)] == \
            [True, True, True, False, False]
        assert s.daily_attempt_count("ur:a", "2026-12-09") == 3
        # 换一天、换一个账号都是独立额度
        assert s.try_consume_daily_attempt("ur:a", "2026-12-10", 3)
        assert s.try_consume_daily_attempt("ur:b", "2026-12-09", 3)
        # 0 = 不限制，但照样计数
        assert all(s.try_consume_daily_attempt("ur:c", "2026-12-09", 0) for _ in range(10))
        assert s.daily_attempt_count("ur:c", "2026-12-09") == 10
    finally:
        s.close()


def test_consume_is_atomic_across_threads(tmp_path):
    s = Store(db_path=tmp_path / "t.db")
    ok = []
    lock = threading.Lock()

    def worker():
        for _ in range(10):
            r = s.try_consume_daily_attempt("ur:a", "2026-12-09", 25)
            with lock:
                ok.append(r)

    try:
        ts = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert ok.count(True) == 25
        assert s.daily_attempt_count("ur:a", "2026-12-09") == 25
    finally:
        s.close()


def test_old_days_cleaned(tmp_path):
    s = Store(db_path=tmp_path / "t.db")
    try:
        s.try_consume_daily_attempt("ur:a", "2020-01-01", 0)
        s.try_consume_daily_attempt("ur:a", Engine.beijing_day(), 0)
        out = s.cleanup_old_records()
        assert out["daily_attempts"] == 1
        assert s.daily_attempt_count("ur:a", Engine.beijing_day()) == 1
    finally:
        s.close()


# ---------- 引擎 ----------

def test_key_is_urnetwork_user_not_local_id():
    assert Engine.daily_key({"id": 7, "user_id": "u-123"}) == "ur:u-123"
    assert Engine.daily_key({"id": 7, "user_id": None}) == "acc:7"


def test_no_limit_by_default(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(config, "DAILY_ATTEMPT_LIMIT", 0)
    providers = [_provider(f"bbbbbbb{i:07d}") for i in range(4)]
    engine, store, _ = _make_engine(tmp_path, monkeypatch, providers, plan_pro=True, probe_fn=_dead_probe)
    assert engine.daily_remaining(store.list_accounts()[0]) is None
    engine.start(_base_config(max_attempts=4, skip_used=False))
    assert _wait_until(lambda: not engine.running, timeout=20)
    assert engine.stats["attempts"] == 4


def test_run_stops_at_daily_limit(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(config, "DAILY_ATTEMPT_LIMIT", 2)
    providers = [_provider(f"ccccccc{i:07d}") for i in range(6)]
    engine, store, _ = _make_engine(tmp_path, monkeypatch, providers, plan_pro=True, probe_fn=_dead_probe)
    engine.start(_base_config(max_attempts=10, skip_used=False))
    assert _wait_until(lambda: not engine.running, timeout=20)
    assert engine.stats["attempts"] == 2
    acc = store.list_accounts()[0]
    assert engine.daily_remaining(acc) == 0
    assert any("今天的 2 次尝试已用完" in e["msg"] for e in engine.recent_logs())


def test_start_refused_when_all_exhausted(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(config, "DAILY_ATTEMPT_LIMIT", 1)
    engine, store, _ = _make_engine(tmp_path, monkeypatch, [_provider("ddddddd0000001")], plan_pro=True)
    acc = store.list_accounts()[0]
    assert store.try_consume_daily_attempt(engine.daily_key(acc), engine.beijing_day(), 1)
    with pytest.raises(ValueError, match="今天的尝试次数已用完"):
        engine.start(_base_config())
    assert not engine.running


def test_one_exhausted_account_does_not_stop_others(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(config, "DAILY_ATTEMPT_LIMIT", 3)
    providers = [_provider(f"eeeeeee{i:07d}") for i in range(8)]
    engine, store, _ = _make_engine(tmp_path, monkeypatch, providers, plan_pro=True,
                                    probe_fn=_dead_probe, accounts=2)
    a1, a2 = store.list_accounts()
    for _ in range(3):
        store.try_consume_daily_attempt(engine.daily_key(a1), engine.beijing_day(), 3)
    engine.start(_base_config(max_attempts=10, skip_used=False))
    assert _wait_until(lambda: not engine.running, timeout=20)
    # 账号1 一开始就被排除，账号2 用满自己的 3 次
    assert engine.stats["attempts"] == 3
    assert engine.daily_remaining(a2) == 0


def test_conf_file_sets_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "_ENV_SET", set())
    old = config.DAILY_ATTEMPT_LIMIT
    try:
        (tmp_path / config.AGENT_CONFIG_FILENAME).write_text("DAILY_ATTEMPT_LIMIT=50\n", encoding="utf-8")
        config.load_server_config()
        assert config.DAILY_ATTEMPT_LIMIT == 50
        (tmp_path / config.AGENT_CONFIG_FILENAME).write_text("DAILY_ATTEMPT_LIMIT=-5\n", encoding="utf-8")
        config.load_server_config()
        assert config.DAILY_ATTEMPT_LIMIT == 0
    finally:
        config.DAILY_ATTEMPT_LIMIT = old
