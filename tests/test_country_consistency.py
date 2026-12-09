"""国家参数一致性 + country_mismatch 分类 + 统计细分 + 用时定格 + 缓存前缀清理
测试（全部假数据，不联网）。

覆盖用户实测发现的问题：
- 空间选 JP 却扫出 US：POST /agent/runs 时 country_location_id（US）与
  country_code（JP）不一致无人校验。现以 location_id 为准查国家代码，
  不一致返回 400“国家参数不一致”。
- 国家不符曾归到 datacenter：现为 country_mismatch，不写提供商缓存。
- 统计条全 0：stats 新增 by_verdict（8 个固定键）按淘汰原因计数。
- 停止后用时继续走：ended_at 定格（停止与自然结束都定格）。
- --clear-cache-reason-prefix 按 reason 前缀清理被污染的缓存。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config  # noqa: E402
from app.main import main  # noqa: E402
from app.probe import ProbeError  # noqa: E402
from app.store import Store  # noqa: E402
from test_agent import _agent_client, _make_agent_engine, agent_env  # noqa: E402,F401
from test_engine_fake import (  # noqa: E402
    _base_config, _good_detectors, _good_ipapi, _make_engine, _provider,
    _wait_until)
from test_server_mode import server_env  # noqa: E402,F401


# ---------- 一、POST /agent/runs 国家参数一致性 ----------
def test_runs_location_code_mismatch_400(agent_env):
    """location_id 是 US、country_code 是 JP：400 且含“国家参数不一致”。"""
    client = _agent_client(agent_env)
    body = _base_config(country_location_id="loc-us", country_code="JP",
                        confirm_wait_sec=10)
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 400, resp.text
    assert "国家参数不一致" in resp.text
    assert "US" in resp.text and "JP" in resp.text
    assert agent_env["env"]["engine"].running is False


def test_runs_no_country_400(agent_env):
    """两个国家参数都不给：400“请选择国家”。"""
    client = _agent_client(agent_env)
    body = _base_config(country_location_id="", country_code="",
                        confirm_wait_sec=10)
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 400, resp.text
    assert "请选择国家" in resp.text


def test_runs_only_location_id_uses_jp(agent_env, monkeypatch):
    """只传 JP 的 location_id：枚举用的和核对用的都是 JP。"""
    engine, clients, _aid = _make_agent_engine(
        agent_env["store"], monkeypatch, [_provider("client-aaa")])
    seen = {"locations": []}
    orig_find = clients[0].find_providers

    def recording(location_id, exclude_client_ids=None, count=200):
        seen["locations"].append(location_id)
        return orig_find(location_id, exclude_client_ids, count)

    clients[0].find_providers = recording
    client = _agent_client(agent_env, engine)
    body = _base_config(country_location_id="loc-jp", country_code="",
                        confirm_wait_sec=10)
    resp = client.post("/agent/runs", json=body, headers=agent_env["headers"])
    assert resp.status_code == 200, resp.text
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert seen["locations"] == ["loc-jp"]
    assert engine.config["country_location_id"] == "loc-jp"
    assert engine.config["country_code"] == "JP"
    # 假 ip-api 返回 US，与 JP 核对不上：应记为 country_mismatch。
    assert engine.stats["by_verdict"]["country_mismatch"] == 1


# ---------- 二、country_mismatch：计数、不写缓存、保留记录与日志 ----------
def test_country_mismatch_counted_not_cached(tmp_path, monkeypatch):
    engine, store, clients = _make_engine(
        tmp_path, monkeypatch, [_provider("aaaaaaa0000001")])
    engine.start(_base_config(country_location_id="loc-jp", country_code="JP"))
    assert _wait_until(lambda: not engine.running, timeout=15)
    assert engine.stats["rejected"] == 1
    assert engine.stats["by_verdict"]["country_mismatch"] == 1
    assert set(engine.stats["by_verdict"]) == {
        "dead", "datacenter", "high_risk", "blacklist",
        "isp_mismatch", "unstable", "detector_failed", "country_mismatch"}
    assert all(v == 0 for k, v in engine.stats["by_verdict"].items()
               if k != "country_mismatch")
    # 不写提供商缓存。
    assert store.get_cache("aaaaaaa0000001") is None
    # attempt 历史记录和日志行保留。
    attempts = store.list_attempts()
    assert len(attempts) == 1
    assert attempts[0]["verdict"] == "country_mismatch"
    msgs = " ".join(e.get("msg", "") for e in engine.recent_logs())
    assert "国家不符：US（要求 JP）" in msgs


# ---------- 三、by_verdict 各类计数 ----------
def _run_one(tmp_path, monkeypatch, subdir, providers, probe_fn=None,
             detector_fns=None, cfg_overrides=None):
    """在独立子目录里跑一次引擎，返回 (engine, store)。"""
    sub = tmp_path / subdir
    sub.mkdir()
    engine, store, _clients = _make_engine(
        sub, monkeypatch, providers, probe_fn=probe_fn,
        detector_fns=detector_fns)
    engine.start(_base_config(**(cfg_overrides or {})))
    assert _wait_until(lambda: not engine.running, timeout=15)
    return engine, store


def test_by_verdict_counts_dead_datacenter_mismatch(tmp_path, monkeypatch):
    # dead：探测连不上。
    def dead_probe(host, port, token, timeout=8.0):
        raise ProbeError("连不上代理")

    engine, store = _run_one(tmp_path, monkeypatch, "dead",
                             [_provider("aaaaaaa0000001")], probe_fn=dead_probe)
    assert engine.stats["rejected"] == 1
    assert engine.stats["by_verdict"]["dead"] == 1
    assert sum(engine.stats["by_verdict"].values()) == 1
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "dead"

    # datacenter：ip-api hosting=true。
    detectors = _good_detectors()
    detectors["ipapi"] = lambda ip: {**_good_ipapi(ip), "hosting": True}
    engine, store = _run_one(tmp_path, monkeypatch, "dc",
                             [_provider("aaaaaaa0000001")],
                             detector_fns=detectors)
    assert engine.stats["rejected"] == 1
    assert engine.stats["by_verdict"]["datacenter"] == 1
    assert sum(engine.stats["by_verdict"].values()) == 1
    assert store.get_cache("aaaaaaa0000001")["verdict"] == "datacenter"

    # country_mismatch：要求 JP，假出口是 US。
    engine, store = _run_one(
        tmp_path, monkeypatch, "mismatch", [_provider("aaaaaaa0000001")],
        cfg_overrides={"country_location_id": "loc-jp", "country_code": "JP"})
    assert engine.stats["rejected"] == 1
    assert engine.stats["by_verdict"]["country_mismatch"] == 1
    assert sum(engine.stats["by_verdict"].values()) == 1
    assert store.get_cache("aaaaaaa0000001") is None


# ---------- 四、用时定格 ----------
def test_elapsed_freezes_after_stop(tmp_path, monkeypatch):
    """停止后 elapsed_seconds() 不再增长。"""
    engine, store, clients = _make_engine(
        tmp_path, monkeypatch, [_provider("aaaaaaa0000001")], plan_pro=True)
    engine.start(_base_config(confirm_wait_sec=30))
    assert _wait_until(lambda: engine.stats["attempts"] >= 1, timeout=10)
    time.sleep(0.2)
    engine.stop()
    e1 = engine.elapsed_seconds()
    time.sleep(0.3)
    e2 = engine.elapsed_seconds()
    assert e1 == e2
    assert e1 > 0
    assert engine.ended_at is not None
    assert _wait_until(lambda: not engine.running, timeout=15)


def test_elapsed_freezes_after_natural_end(tmp_path, monkeypatch):
    """自然结束后 elapsed_seconds() 不再增长。"""
    engine, store, clients = _make_engine(
        tmp_path, monkeypatch, [_provider("aaaaaaa0000001")])
    engine.start(_base_config(country_location_id="loc-jp", country_code="JP"))
    assert _wait_until(lambda: not engine.running, timeout=15)
    e1 = engine.elapsed_seconds()
    time.sleep(0.3)
    e2 = engine.elapsed_seconds()
    assert e1 == e2
    assert e1 > 0


# ---------- 五、--clear-cache-reason-prefix ----------
def test_clear_cache_reason_prefix(tmp_path):
    store = Store(db_path=tmp_path / "test.db")
    store.set_cache("p1", "JP", "country_mismatch", "国家不符：US（要求 JP）", 3600)
    store.set_cache("p2", "JP", "country_mismatch", "国家不符：JP（要求 US）", 3600)
    store.set_cache("p3", "US", "datacenter", "ip-api：机房 IP（hosting=true）", 3600)
    store.set_cache("p4", "US", "dead", "国家不符_下划线", 3600)
    n = store.clear_cache_reason_prefix("国家不符")
    assert n == 3
    assert store.get_cache("p1") is None
    assert store.get_cache("p2") is None
    assert store.get_cache("p4") is None
    assert store.get_cache("p3") is not None
    # LIKE 转义：前缀里的 _ 只按字面匹配，不会把“国家不符X”也删掉。
    store.set_cache("p5", "US", "dead", "国家不符X", 3600)
    assert store.clear_cache_reason_prefix("国家不符_") == 0
    assert store.get_cache("p5") is not None
    store.close()


def test_clear_cache_reason_prefix_cli(tmp_path, capsys):
    """维护命令：python -m app.main --clear-cache-reason-prefix "国家不符"
    --data-dir <dir>，打印删除条数后退出。"""
    # main() 用的数据库是 <data-dir>/urfilter.db，测试数据要写在同一个文件里。
    store = Store(db_path=tmp_path / "urfilter.db")
    store.set_cache("aaaaaaa0000001", "JP", "country_mismatch",
                    "国家不符：US（要求 JP）", 3600)
    store.set_cache("aaaaaaa0000002", "US", "qualified", "评分 95", 3600)
    store.close()
    old_data_dir = config.DATA_DIR
    old_db = config.DB_PATH
    old_config = config.CONFIG_PATH
    old_secret = config.SECRET_FILE
    old_master = config.MASTER_KEY_PATH
    try:
        rc = main(["--clear-cache-reason-prefix", "国家不符",
                   "--data-dir", str(tmp_path)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "1 条" in out
        store2 = Store(db_path=tmp_path / "urfilter.db")
        assert store2.get_cache("aaaaaaa0000001") is None
        assert store2.get_cache("aaaaaaa0000002") is not None
        store2.close()
    finally:
        config.apply_overrides(data_dir=str(old_data_dir))
        config.DB_PATH = old_db
        config.CONFIG_PATH = old_config
        config.SECRET_FILE = old_secret
        config.MASTER_KEY_PATH = old_master
