"""国家中文名、地区下拉与缓存清理测试（全部假数据，不联网）。

覆盖四：国家下拉显示中文名（英文代码）· N 个提供商；常用国家置顶，
置顶组内部和其余国家都按提供商数量从多到少排序。
覆盖五：地区汇总（按 location.region 计数，美国州显示中文名）、
10 分钟缓存、枚举失败回退。
覆盖八：--clear-cache-reason 只删被误写的 detector_failed 记录。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import api as api_module  # noqa: E402
from app import config  # noqa: E402
from app.api import REGIONS_CACHE_TTL, build_app  # noqa: E402
from app.main import main  # noqa: E402
from app.store import Store  # noqa: E402
from test_engine_fake import FakeClient, _make_engine, _provider  # noqa: E402

TOKEN = config.API_TOKEN


def _local_client(engine, store):
    app = build_app(store, engine, server_mode=False)
    return TestClient(app, base_url="http://127.0.0.1:18789")


def _headers():
    return {"X-URF-Token": TOKEN}


_FAKE_LOCATIONS = [
    {"location_id": "loc-us", "country_code": "US", "name": "United States", "provider_count": 500},
    {"location_id": "loc-se", "country_code": "SE", "name": "Sweden", "provider_count": 199},
    {"location_id": "loc-jp", "country_code": "JP", "name": "Japan", "provider_count": 300},
    {"location_id": "loc-kr", "country_code": "KR", "name": "South Korea", "provider_count": 250},
    {"location_id": "loc-hk", "country_code": "HK", "name": "Hong Kong", "provider_count": 100},
    {"location_id": "loc-gb", "country_code": "GB", "name": "United Kingdom", "provider_count": 50},
    {"location_id": "loc-zz", "country_code": "ZZ", "name": "Unknown Land", "provider_count": 10},
]


def test_countries_chinese_names_and_pinned_order(tmp_path, monkeypatch):
    engine, store, _clients = _make_engine(tmp_path, monkeypatch, [], plan_pro=True)
    monkeypatch.setattr(api_module.URClient, "get_locations",
                        staticmethod(lambda: list(_FAKE_LOCATIONS)))
    client = _local_client(engine, store)
    resp = client.get("/api/countries", headers=_headers())
    assert resp.status_code == 200
    rows = resp.json()
    # 置顶组在前（组内按数量降序），其余按数量降序。
    assert [r["country_code"] for r in rows] == ["US", "JP", "KR", "HK", "GB", "SE", "ZZ"]
    by_code = {r["country_code"]: r for r in rows}
    assert by_code["SE"]["name_zh"] == "瑞典"
    assert by_code["US"]["name_zh"] == "美国"
    assert by_code["JP"]["name_zh"] == "日本"
    assert by_code["KR"]["name_zh"] == "韩国"
    assert by_code["HK"]["name_zh"] == "香港"
    assert by_code["GB"]["name_zh"] == "英国"
    assert by_code["ZZ"]["name_zh"] == "Unknown Land"  # 未收录时回退到接口原名


class CountingClient(FakeClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.find_calls = 0

    def find_providers(self, location_id, exclude_client_ids=None, count=200):
        self.find_calls += 1
        return super().find_providers(location_id, exclude_client_ids)


def _region_provider(client_id, region):
    return _provider(client_id, region=region)


def test_regions_aggregation_us_state_names_and_cache(tmp_path, monkeypatch):
    providers = [
        _region_provider("aaaaaaa0000001", "California"),
        _region_provider("aaaaaaa0000002", "California"),
        _region_provider("aaaaaaa0000003", "California"),
        _region_provider("aaaaaaa0000004", "Texas"),
        _region_provider("aaaaaaa0000005", "Texas"),
        _region_provider("aaaaaaa0000006", "New York"),
        _region_provider("aaaaaaa0000007", ""),  # 无地区：不计入下拉
    ]
    engine, store, clients = _make_engine(
        tmp_path, monkeypatch, providers, plan_pro=True)
    counting = CountingClient(providers=providers, plan_pro=True)
    engine.client_factory = lambda api_key: counting
    client = _local_client(engine, store)
    resp = client.get("/api/regions?location_id=loc-us&country_code=US",
                      headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["cached"] is False
    assert body["regions"] == [
        {"name": "California", "label": "加利福尼亚州 California", "count": 3},
        {"name": "Texas", "label": "得克萨斯州 Texas", "count": 2},
        {"name": "New York", "label": "纽约州 New York", "count": 1},
    ]
    # 第二次请求命中缓存，不再枚举。
    calls_after_first = counting.find_calls
    resp2 = client.get("/api/regions?location_id=loc-us&country_code=US",
                       headers=_headers())
    assert resp2.json()["cached"] is True
    assert resp2.json()["regions"] == body["regions"]
    assert counting.find_calls == calls_after_first
    # 换一个国家会重新枚举。
    client.get("/api/regions?location_id=loc-fr&country_code=FR", headers=_headers())
    assert counting.find_calls > calls_after_first


def test_regions_non_us_keeps_english_name(tmp_path, monkeypatch):
    providers = [_region_provider("aaaaaaa0000001", "Île-de-France"),
                 _region_provider("aaaaaaa0000002", "Île-de-France"),
                 _region_provider("aaaaaaa0000003", "Provence")]
    engine, store, _clients = _make_engine(
        tmp_path, monkeypatch, providers, plan_pro=True)
    client = _local_client(engine, store)
    resp = client.get("/api/regions?location_id=loc-fr&country_code=FR",
                      headers=_headers())
    assert resp.status_code == 200
    assert resp.json()["regions"] == [
        {"name": "Île-de-France", "label": "Île-de-France", "count": 2},
        {"name": "Provence", "label": "Provence", "count": 1},
    ]


def test_regions_failure_returns_empty_for_text_input_fallback(tmp_path, monkeypatch):
    engine, store, clients = _make_engine(
        tmp_path, monkeypatch, [_provider("aaaaaaa0000001")], plan_pro=True)

    def _boom(location_id, exclude_client_ids=None, count=200):
        raise RuntimeError("boom")

    clients[0].find_providers = _boom
    client = _local_client(engine, store)
    resp = client.get("/api/regions?location_id=loc-us&country_code=US",
                      headers=_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["regions"] == []
    assert "error" in body


def test_regions_cache_ttl_is_10_minutes():
    assert REGIONS_CACHE_TTL == 600


def test_clear_cache_reason_only_removes_miswritten_rows(tmp_path):
    store = Store(db_path=tmp_path / "test.db")
    # 误写：建代理失败被记成 detector_failed。
    store.set_cache("aaaaaaa0000001", "US", "detector_failed", "建代理失败：槽位已满", 3600)
    store.set_cache("aaaaaaa0000002", "US", "detector_failed", "建代理失败：频率限制", 3600)
    # 真实检测失败：reason 是检测站的失败信息，必须保留。
    store.set_cache("aaaaaaa0000003", "US", "detector_failed", "ipapi 超时；ippure 无响应", 3600)
    # 其他 verdict，必须保留。
    store.set_cache("aaaaaaa0000004", "US", "qualified", "评分 95", 3600)
    store.set_cache("aaaaaaa0000005", "US", "dead", "代理连不上", 3600)
    n = store.clear_cache_reason("detector_failed")
    assert n == 2
    assert store.get_cache("aaaaaaa0000001") is None
    assert store.get_cache("aaaaaaa0000002") is None
    assert store.get_cache("aaaaaaa0000003") is not None
    assert store.get_cache("aaaaaaa0000004") is not None
    assert store.get_cache("aaaaaaa0000005") is not None
    store.close()


def test_clear_cache_reason_cli(tmp_path, monkeypatch, capsys):
    """维护命令：python -m app.main --clear-cache-reason detector_failed
    --data-dir <dir>，打印删除条数后退出。"""
    # main() 用的数据库是 <data-dir>/urfilter.db，测试数据要写在同一个文件里。
    store = Store(db_path=tmp_path / "urfilter.db")
    store.set_cache("aaaaaaa0000001", "US", "detector_failed", "建代理失败：槽位已满", 3600)
    store.set_cache("aaaaaaa0000002", "US", "qualified", "评分 95", 3600)
    store.close()
    old_data_dir = config.DATA_DIR
    old_db = config.DB_PATH
    old_config = config.CONFIG_PATH
    old_secret = config.SECRET_FILE
    old_master = config.MASTER_KEY_PATH
    try:
        rc = main(["--clear-cache-reason", "detector_failed", "--data-dir", str(tmp_path)])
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
