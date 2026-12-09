"""urfilter allow-origin：把 Muse 空间等网页的地址写进 urfilter.conf。"""
import pytest

from app import config


@pytest.fixture
def conf_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path


def test_normalize_accepts_pasted_urls():
    n = config.normalize_origin
    assert n("https://Abc-1.metaaivm.com") == "https://abc-1.metaaivm.com"
    assert n("  https://abc.metaaivm.com/  ") == "https://abc.metaaivm.com"
    assert n("https://abc.metaaivm.com/some/page?x=1#y") == "https://abc.metaaivm.com"
    assert n("https://abc.example.com:8443") == "https://abc.example.com:8443"


@pytest.mark.parametrize("bad", ["", "abc.com", "http://abc.com", "https://", "https://a b.com",
                                 "https://abc.com\nAGENT_CORS_ORIGINS=*", "javascript:alert(1)"])
def test_normalize_rejects(bad):
    with pytest.raises(ValueError):
        config.normalize_origin(bad)


def test_add_keeps_other_lines_and_dedupes(conf_dir):
    p = conf_dir / config.AGENT_CONFIG_FILENAME
    p.write_text("# 注释\nPUSH_SERVICE=pushplus\n# AGENT_CORS_ORIGINS=https://<空间域名>\nMAX_ACCOUNTS=2\n", encoding="utf-8")
    assert config.add_cors_origin("https://a.metaaivm.com/") == ["https://a.metaaivm.com"]
    assert config.add_cors_origin("https://b.metaaivm.com") == ["https://a.metaaivm.com", "https://b.metaaivm.com"]
    assert config.add_cors_origin("https://a.metaaivm.com") == ["https://a.metaaivm.com", "https://b.metaaivm.com"]
    text = p.read_text(encoding="utf-8")
    assert "PUSH_SERVICE=pushplus" in text and "MAX_ACCOUNTS=2" in text and "# 注释" in text
    assert text.count("\nAGENT_CORS_ORIGINS=") == 1
    assert "AGENT_CORS_ORIGINS=https://a.metaaivm.com,https://b.metaaivm.com" in text


def test_add_creates_file(conf_dir):
    assert config.add_cors_origin("https://x.metaaivm.com") == ["https://x.metaaivm.com"]
    assert (conf_dir / config.AGENT_CONFIG_FILENAME).read_text(encoding="utf-8").strip() == \
        "AGENT_CORS_ORIGINS=https://x.metaaivm.com"


def test_loaded_after_write(conf_dir, monkeypatch):
    monkeypatch.setattr(config, "_ENV_SET", set())
    old = config.AGENT_CORS_ORIGINS
    try:
        config.add_cors_origin("https://x.metaaivm.com")
        config.load_server_config()
        assert config.agent_cors_origins() == ["https://x.metaaivm.com"]
    finally:
        config.AGENT_CORS_ORIGINS = old
