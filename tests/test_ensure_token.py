"""--ensure-agent-token：安装脚本重复运行时，不能让手机上已有的令牌失效。"""
from app import config
from app import main as main_mod
from app.agent import hash_agent_token
from app.store import Store


def _run(tmp_path, capsys, *extra):
    old = (config.DATA_DIR, config.DB_PATH, config.CONFIG_PATH, config.SECRET_FILE, config.MASTER_KEY_PATH)
    try:
        rc = main_mod.main(["--data-dir", str(tmp_path), *extra])
    finally:
        (config.DATA_DIR, config.DB_PATH, config.CONFIG_PATH, config.SECRET_FILE, config.MASTER_KEY_PATH) = old
    return rc, capsys.readouterr().out


def test_ensure_creates_once_then_keeps(tmp_path, capsys):
    rc, out = _run(tmp_path, capsys, "--ensure-agent-token")
    assert rc == 0
    token = [l.strip() for l in out.splitlines() if l.strip() and "令牌" not in l][0]
    store = Store(db_path=tmp_path / "urfilter.db")
    try:
        assert store.get_active_agent_token_hashes() == [hash_agent_token(token)]
    finally:
        store.close()

    rc, out2 = _run(tmp_path, capsys, "--ensure-agent-token")
    assert rc == 0
    assert token not in out2
    assert "保持不变" in out2
    store = Store(db_path=tmp_path / "urfilter.db")
    try:
        assert store.get_active_agent_token_hashes() == [hash_agent_token(token)]
    finally:
        store.close()
