"""SQLite 存储：账号、代理（含状态）、提供商缓存、筛选记录、结果。

代理状态：testing（测试中）、qualified（合格）、deleted（已删除）、
abandoned（清理失败，残留）。启动时残留的 testing 代理会被删除。
API Key 不进数据库，见 security.py。
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

from . import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    user_id TEXT,
    email_masked TEXT,
    network_name TEXT,
    plan_pro INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS proxies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    client_id TEXT NOT NULL UNIQUE,
    provider_client_id TEXT,
    status TEXT NOT NULL DEFAULT 'testing',
    host TEXT,
    http_port INTEGER,
    https_port INTEGER,
    ip TEXT,
    country TEXT,
    isp TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_cache (
    provider_client_id TEXT PRIMARY KEY,
    country_code TEXT,
    verdict TEXT NOT NULL,
    reason TEXT,
    expires_at REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    account_id INTEGER,
    provider_client_id TEXT,
    verdict TEXT NOT NULL,
    reason TEXT,
    latency_ms REAL,
    ip TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proxy_client_id TEXT NOT NULL,
    account_id INTEGER,
    ip TEXT NOT NULL,
    country TEXT,
    country_code TEXT,
    region TEXT,
    city TEXT,
    isp TEXT,
    org TEXT,
    asn TEXT,
    latency_ms REAL,
    score INTEGER,
    checks_json TEXT,
    provider_client_id TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    password_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    success INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT 'yaml',
    created_at REAL NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    last_access_at REAL
);
CREATE TABLE IF NOT EXISTS agent_tokens (
    token_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS daily_attempts (
    account_key TEXT NOT NULL,
    day TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_key, day)
);
CREATE INDEX IF NOT EXISTS idx_proxies_status ON proxies(status);
CREATE INDEX IF NOT EXISTS idx_attempts_run ON attempts(run_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_ip ON login_attempts(ip, created_at);
"""


class Store:
    def __init__(self, db_path: Path | None = None):
        config.ensure_data_dir()
        self.db_path = db_path or config.DB_PATH
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- 通用 --
    def _execute(self, sql, params=()):
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _fetchone(self, sql, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def _fetchall(self, sql, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    @staticmethod
    def _row_to_dict(row):
        return dict(row) if row is not None else None

    # -- 每日尝试次数（体验版限额用，按 URnetwork 账号 + 自然日计数） --
    def daily_attempt_count(self, account_key: str, day: str) -> int:
        row = self._fetchone("SELECT count FROM daily_attempts WHERE account_key = ? AND day = ?",
                             (account_key, day))
        return int(row["count"]) if row else 0

    def try_consume_daily_attempt(self, account_key: str, day: str, limit: int) -> bool:
        """额度内就计一次并返回 True；已用完返回 False。查和扣在同一把锁里，
        多个工作线程并行时不会超额。limit <= 0 表示不限制（仍然计数）。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT count FROM daily_attempts WHERE account_key = ? AND day = ?",
                (account_key, day)).fetchone()
            used = int(row["count"]) if row else 0
            if limit > 0 and used >= limit:
                return False
            self._conn.execute(
                "INSERT INTO daily_attempts (account_key, day, count) VALUES (?, ?, 1)"
                " ON CONFLICT(account_key, day) DO UPDATE SET count = count + 1",
                (account_key, day))
            self._conn.commit()
            return True

    def delete_daily_attempts_before(self, day: str) -> int:
        cur = self._execute("DELETE FROM daily_attempts WHERE day < ?", (day,))
        return cur.rowcount

    # -- 账号 --
    def add_account(self, label, user_id, email_masked, network_name, plan_pro):
        cur = self._execute(
            "INSERT INTO accounts (label, user_id, email_masked, network_name, plan_pro, enabled, created_at)"
            " VALUES (?, ?, ?, ?, ?, 1, ?)",
            (label, user_id, email_masked, network_name, 1 if plan_pro else 0, time.time()),
        )
        return cur.lastrowid

    def list_accounts(self):
        return [self._row_to_dict(r) for r in self._fetchall("SELECT * FROM accounts ORDER BY id")]

    def get_account(self, account_id):
        return self._row_to_dict(self._fetchone("SELECT * FROM accounts WHERE id = ?", (account_id,)))

    def update_account(self, account_id, **fields):
        allowed = {"label", "user_id", "email_masked", "network_name", "plan_pro", "enabled"}
        sets = ", ".join(f"{k} = ?" for k in fields if k in allowed)
        if not sets:
            return
        self._execute(
            f"UPDATE accounts SET {sets} WHERE id = ?",
            tuple(fields[k] for k in fields if k in allowed) + (account_id,),
        )

    def delete_account(self, account_id):
        self._execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def next_account_label(self) -> str:
        rows = self._fetchall("SELECT label FROM accounts")
        used = {r["label"] for r in rows}
        n = 1
        while f"账号{n}" in used:
            n += 1
        return f"账号{n}"

    # -- 代理 --
    def add_proxy(self, account_id, client_id, provider_client_id, host, http_port, https_port):
        now = time.time()
        cur = self._execute(
            "INSERT INTO proxies (account_id, client_id, provider_client_id, status, host, http_port, https_port, created_at, updated_at)"
            " VALUES (?, ?, ?, 'testing', ?, ?, ?, ?, ?)",
            (account_id, client_id, provider_client_id, host, http_port, https_port, now, now),
        )
        return cur.lastrowid

    def update_proxy(self, client_id, **fields):
        allowed = {"status", "provider_client_id", "host", "http_port", "https_port", "ip", "country", "isp"}
        sets = ", ".join(f"{k} = ?" for k in fields if k in allowed)
        if not sets:
            return
        self._execute(
            f"UPDATE proxies SET {sets}, updated_at = ? WHERE client_id = ?",
            tuple(fields[k] for k in fields if k in allowed) + (time.time(), client_id),
        )

    def get_proxy(self, client_id):
        return self._row_to_dict(self._fetchone("SELECT * FROM proxies WHERE client_id = ?", (client_id,)))

    def list_proxies(self, status=None):
        if status:
            rows = self._fetchall("SELECT * FROM proxies WHERE status = ? ORDER BY created_at DESC", (status,))
        else:
            rows = self._fetchall("SELECT * FROM proxies ORDER BY created_at DESC")
        return [self._row_to_dict(r) for r in rows]

    def list_testing_proxies(self):
        return self.list_proxies(status="testing")

    # -- 提供商缓存 --
    def get_cache(self, provider_client_id):
        row = self._fetchone(
            "SELECT * FROM provider_cache WHERE provider_client_id = ?", (provider_client_id,)
        )
        if row is None:
            return None
        d = self._row_to_dict(row)
        if d["expires_at"] < time.time():
            return None
        return d

    def set_cache(self, provider_client_id, country_code, verdict, reason, ttl_seconds):
        now = time.time()
        self._execute(
            "INSERT OR REPLACE INTO provider_cache"
            " (provider_client_id, country_code, verdict, reason, expires_at, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (provider_client_id, country_code, verdict, reason, now + ttl_seconds, now),
        )

    def clear_cache(self):
        self._execute("DELETE FROM provider_cache")

    def clear_cache_reason(self, value: str) -> int:
        """删除 provider_cache 里被误写的记录：verdict 等于 value 且 reason
        以“建代理失败”开头（建代理失败不是提供商问题，不该进缓存），或
        reason 本身就等于 value。返回删除条数。真实的检测失败记录（reason
        是检测站的失败信息）不受影响，其他 verdict 也不受影响。"""
        cur = self._execute(
            "DELETE FROM provider_cache WHERE"
            " (verdict = ? AND reason LIKE '建代理失败%') OR reason = ?",
            (value, value),
        )
        return cur.rowcount

    def clear_cache_reason_prefix(self, prefix: str) -> int:
        """删除 provider_cache 里 reason 以 prefix 开头的全部记录
        （如“国家不符”开头的国家参数污染记录）。返回删除条数。
        LIKE 通配符在前缀里会被转义，只按字面匹配。"""
        escaped = (prefix.replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
        cur = self._execute(
            "DELETE FROM provider_cache WHERE reason LIKE ? ESCAPE '\\'",
            (escaped + "%",),
        )
        return cur.rowcount

    # -- 筛选记录 --
    def add_attempt(self, run_id, account_id, provider_client_id, verdict, reason, latency_ms=None, ip=None):
        self._execute(
            "INSERT INTO attempts (run_id, account_id, provider_client_id, verdict, reason, latency_ms, ip, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, account_id, provider_client_id, verdict, reason, latency_ms, ip, time.time()),
        )

    def list_attempts(self, run_id=None, limit=200):
        if run_id:
            rows = self._fetchall(
                "SELECT * FROM attempts WHERE run_id = ? ORDER BY created_at DESC LIMIT ?",
                (run_id, limit),
            )
        else:
            rows = self._fetchall("SELECT * FROM attempts ORDER BY created_at DESC LIMIT ?", (limit,))
        return [self._row_to_dict(r) for r in rows]

    # -- 结果 --
    def add_result(self, proxy_client_id, account_id, ip, country, country_code, region, city,
                   isp, org, asn, latency_ms, score, checks, provider_client_id):
        cur = self._execute(
            "INSERT INTO results (proxy_client_id, account_id, ip, country, country_code, region, city,"
            " isp, org, asn, latency_ms, score, checks_json, provider_client_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (proxy_client_id, account_id, ip, country, country_code, region, city, isp, org,
             asn, latency_ms, score, json.dumps(checks, ensure_ascii=False), provider_client_id, time.time()),
        )
        return cur.lastrowid

    def list_results(self, limit=100):
        rows = self._fetchall("SELECT * FROM results ORDER BY created_at DESC LIMIT ?", (limit,))
        out = []
        for r in rows:
            d = self._row_to_dict(r)
            try:
                d["checks"] = json.loads(d.pop("checks_json") or "{}")
            except (json.JSONDecodeError, TypeError):
                d["checks"] = {}
            out.append(d)
        return out

    def get_result(self, result_id):
        row = self._fetchone("SELECT * FROM results WHERE id = ?", (result_id,))
        d = self._row_to_dict(row)
        if d is None:
            return None
        try:
            d["checks"] = json.loads(d.pop("checks_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            d["checks"] = {}
        return d

    def delete_result(self, result_id):
        self._execute("DELETE FROM results WHERE id = ?", (result_id,))

    # -- 设置 --
    def get_setting(self, key, default=None):
        row = self._fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_setting(self, key, value):
        self._execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value))
        )

    def close(self):
        with self._lock:
            self._conn.close()

    # -- 登录用户（服务器模式，单用户） --
    def set_password_hash(self, password_hash: str) -> None:
        now = time.time()
        self._execute(
            "INSERT INTO users (id, password_hash, created_at, updated_at)"
            " VALUES (1, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash,"
            " updated_at = excluded.updated_at",
            (password_hash, now, now),
        )

    def get_password_hash(self):
        row = self._fetchone("SELECT password_hash FROM users WHERE id = 1")
        return row["password_hash"] if row else None

    def has_password(self) -> bool:
        return self.get_password_hash() is not None

    # -- 会话（服务器模式；数据库里只存令牌哈希） --
    def create_session(self, token_hash: str, expires_at: float) -> None:
        now = time.time()
        self._execute(
            "INSERT INTO sessions (token_hash, created_at, expires_at, last_seen)"
            " VALUES (?, ?, ?, ?)",
            (token_hash, now, expires_at, now),
        )

    def get_session(self, token_hash: str):
        row = self._fetchone("SELECT * FROM sessions WHERE token_hash = ?", (token_hash,))
        d = self._row_to_dict(row)
        if d is None:
            return None
        if d["expires_at"] < time.time():
            self.delete_session(token_hash)
            return None
        return d

    def touch_session(self, token_hash: str) -> None:
        self._execute(
            "UPDATE sessions SET last_seen = ? WHERE token_hash = ?",
            (time.time(), token_hash),
        )

    def delete_session(self, token_hash: str) -> None:
        self._execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def delete_all_sessions(self, except_hash: str | None = None) -> None:
        if except_hash:
            self._execute("DELETE FROM sessions WHERE token_hash != ?", (except_hash,))
        else:
            self._execute("DELETE FROM sessions")

    def delete_expired_sessions(self) -> int:
        cur = self._execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        return cur.rowcount

    # -- Agent 令牌（/agent/* 接口用，只存 SHA-256 哈希，绝不存明文） --
    def create_agent_token(self, token_hash: str) -> None:
        self._execute(
            "INSERT INTO agent_tokens (token_hash, created_at, revoked) VALUES (?, ?, 0)",
            (token_hash, time.time()))

    def get_active_agent_token_hashes(self) -> list:
        rows = self._fetchall(
            "SELECT token_hash FROM agent_tokens WHERE revoked = 0")
        return [row["token_hash"] for row in rows]

    def revoke_agent_tokens(self) -> int:
        """作废全部未作废的 Agent 令牌（旧令牌立即失效），返回作废数量。"""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE agent_tokens SET revoked = 1 WHERE revoked = 0")
            self._conn.commit()
            return cur.rowcount

    # -- 登录尝试（全局计数锁定用；重启不清零） --
    # 单用户工具：不按 IP 区分（X-Forwarded-For 可伪造），所有来源合计连续
    # 输错 LOCKOUT_MAX_ATTEMPTS 次就锁定。ip 列保留但不再用于判定。
    def record_login_attempt(self, success: bool) -> None:
        self._execute(
            "INSERT INTO login_attempts (ip, success, created_at) VALUES (?, ?, ?)",
            ("global", 1 if success else 0, time.time()),
        )

    def failed_attempts(self, window_seconds: float) -> int:
        row = self._fetchone(
            "SELECT COUNT(*) AS n FROM login_attempts"
            " WHERE success = 0 AND created_at > ?",
            (time.time() - window_seconds,),
        )
        return row["n"] if row else 0

    def clear_login_attempts(self) -> None:
        self._execute("DELETE FROM login_attempts")

    # -- 订阅（数据库持久化，重启不失效） --
    def create_subscription(self, sub_id: str, name: str, fmt: str) -> None:
        self._execute(
            "INSERT INTO subscriptions (id, name, format, created_at, revoked)"
            " VALUES (?, ?, ?, ?, 0)",
            (sub_id, name, fmt, time.time()),
        )

    def get_subscription(self, sub_id: str):
        return self._row_to_dict(
            self._fetchone("SELECT * FROM subscriptions WHERE id = ?", (sub_id,))
        )

    def list_subscriptions(self, include_revoked: bool = True):
        if include_revoked:
            rows = self._fetchall("SELECT * FROM subscriptions ORDER BY created_at")
        else:
            rows = self._fetchall(
                "SELECT * FROM subscriptions WHERE revoked = 0 ORDER BY created_at"
            )
        return [self._row_to_dict(r) for r in rows]

    def revoke_subscription(self, sub_id: str) -> None:
        self._execute(
            "UPDATE subscriptions SET revoked = 1 WHERE id = ?", (sub_id,)
        )

    def touch_subscription(self, sub_id: str) -> None:
        self._execute(
            "UPDATE subscriptions SET last_access_at = ? WHERE id = ?",
            (time.time(), sub_id),
        )

    def get_or_create_default_subscription(self):
        """默认订阅：最早的未作废订阅；没有则新建一个。

        兼容旧版：旧版订阅 ID 存在 settings.subscription_id 里，第一次
        调用时把它迁移成一行订阅记录，旧地址继续有效。
        """
        import secrets as _secrets

        rows = self._fetchall(
            "SELECT * FROM subscriptions WHERE revoked = 0 ORDER BY created_at ASC LIMIT 1"
        )
        if rows:
            return self._row_to_dict(rows[0])
        old_id = self.get_setting("subscription_id")
        sub_id = old_id or _secrets.token_urlsafe(24)
        self.create_subscription(sub_id, "默认订阅", "yaml")
        return self.get_subscription(sub_id)

    # -- 定期清理（小机器：每 6 小时跑一次） --
    def cleanup_old_records(self) -> dict:
        """删除过期与陈旧记录：过期会话、30 天前的筛选记录、过期的提供商缓存、
        30 天前的登录尝试记录。合格结果（results）是用户数据，不删。
        返回各项删除数量。"""
        now = time.time()
        out = {}
        out["sessions"] = self.delete_expired_sessions()
        week_ago = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600 - 7 * 86400))
        out["daily_attempts"] = self.delete_daily_attempts_before(week_ago)
        cur = self._execute(
            "DELETE FROM attempts WHERE created_at < ?", (now - 30 * 86400,)
        )
        out["attempts"] = cur.rowcount
        cur = self._execute(
            "DELETE FROM provider_cache WHERE expires_at < ?", (now,)
        )
        out["provider_cache"] = cur.rowcount
        cur = self._execute(
            "DELETE FROM login_attempts WHERE created_at < ?", (now - 30 * 86400,)
        )
        out["login_attempts"] = cur.rowcount
        return out
