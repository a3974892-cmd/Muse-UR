"""SSE 实时推送与日志清空测试（全部假数据，不联网）。

覆盖二：启动筛选后，SSE 客户端能实时收到 log 和 state 事件。
追加（日志清空无效）：点清空后历史接口不再返回旧日志，且新日志仍能
正常写入和推送。
"""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import config  # noqa: E402
from app.api import build_app  # noqa: E402
from test_engine_fake import _base_config, _make_engine, _provider, _wait_until  # noqa: E402


def _local_client(engine, store):
    app = build_app(store, engine, server_mode=False)
    return TestClient(app, base_url="http://127.0.0.1:18789")


def _collect_events(client, token, events, stop):
    with client.stream("GET", f"/api/logs/stream?token={token}") as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if stop.is_set():
                break
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))


def test_sse_receives_log_and_state_events_live(tmp_path, monkeypatch):
    """SSE 流在筛选开始前打开：之后收到的 log/state 只能来自实时推送，
    不能是历史重放。broadcast() 坏掉时一条都收不到。"""
    engine, store, _clients = _make_engine(
        tmp_path, monkeypatch, [_provider("aaaaaaa0000001")], plan_pro=True)
    # 只建一个 app / 一个 TestClient：每个 build_app 都会把
    # engine.log_callback 指向自己的 broadcast，建两个会抢走推送目标。
    client = _local_client(engine, store)
    events, stop = [], threading.Event()
    reader = threading.Thread(target=_collect_events,
                              args=(client, config.API_TOKEN, events, stop),
                              daemon=True)
    reader.start()
    time.sleep(0.5)  # 等 SSE 连接建立（此时历史为空）
    resp = client.post("/api/run/start", json=_base_config(confirm_wait_sec=0),
                       headers={"X-URF-Token": config.API_TOKEN})
    assert resp.status_code == 200
    assert _wait_until(lambda: not engine.running, timeout=15)
    time.sleep(0.5)
    stop.set()
    time.sleep(1.5)  # 等读取线程因心跳醒来退出
    engine.stop()
    types = [e.get("type") for e in events]
    assert "log" in types, f"没收到实时 log 事件，实际收到：{types}"
    assert "state" in types, f"没收到实时 state 事件，实际收到：{types}"
    assert any("开始筛选" in (e.get("msg") or "")
               for e in events if e.get("type") == "log")
    assert any(e.get("type") == "state" and e.get("running") is False
               for e in events)


def test_logs_clear_removes_history_and_new_logs_flow(tmp_path, monkeypatch):
    """清空后：历史里不再有旧日志；之后的新日志仍能正常写入和推送。"""
    engine, store, _clients = _make_engine(
        tmp_path, monkeypatch, [_provider("aaaaaaa0000001")], plan_pro=True)
    engine.log("info", "旧日志一")
    engine.log("info", "旧日志二")
    assert len(engine.recent_logs()) == 2
    client = _local_client(engine, store)
    resp = client.post("/api/logs/clear", headers={"X-URF-Token": config.API_TOKEN})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    # 历史里不再有旧日志（只剩清空后写的一条“日志已清空”标记）。
    assert all("旧日志" not in e.get("msg", "") for e in engine.recent_logs())
    # 新日志仍能正常写入。
    engine.log("info", "新日志")
    assert any(e.get("msg") == "新日志" for e in engine.recent_logs())
    # SSE 重连重放历史时也不再出现旧日志，但能收到新日志。
    events = []
    with client.stream("GET", f"/api/logs/stream?token={config.API_TOKEN}") as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
            if len(events) >= 2:
                break
    msgs = [e.get("msg", "") for e in events if e.get("type") == "log"]
    assert not any("旧日志" in m for m in msgs)
    assert "新日志" in msgs
    engine.stop()
