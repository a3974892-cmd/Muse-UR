"""密钥存储与脱敏。

API Key 加密存储：
- 本地模式：优先用系统密钥环（keyring；Windows 上是凭据管理器，
  由 DPAPI 保护；macOS 是钥匙串；Linux 是 Secret Service）。密钥环不可用时，
  回退到 Fernet 加密文件（密钥文件权限 600，只放数据目录）。
- 服务器模式：不用密钥环。主密钥存在 data/master.key（0600，首次启动生成），
  API Key 用主密钥派生的 Fernet 密钥加密后写加密文件。
密钥绝不写进日志、不出现在任何接口返回里。

登录密码（服务器模式）：只存 PBKDF2-HMAC-SHA256 哈希（标准库实现，
60 万次迭代 + 随机盐），不存明文。会话令牌只存 SHA-256 哈希。
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet

from . import config

_SERVICE = "urfilter"

_lock = threading.Lock()
_fernet = None
_server_fernet = None
_secrets_cache = {}


def mask_email(email: str) -> str:
    """邮箱打码：只留本地部分前 2 个字符，如 sa******。"""
    if not email or "@" not in email:
        return "******"
    local, domain = email.split("@", 1)
    head = local[:2] if len(local) >= 2 else local[:1]
    return f"{head}******@{domain}" if domain else f"{head}******"


def mask_token(token: str) -> str:
    """代理 token 打码：默认遮挡，只留首尾各 4 位。"""
    if not token:
        return "****"
    if len(token) <= 8:
        return token[:2] + "****"
    return token[:4] + "****" + token[-4:]


def mask_api_key(api_key: str) -> str:
    """API Key 打码：只留前缀 urn_ 和末尾 4 位。"""
    if not api_key:
        return "****"
    if len(api_key) <= 8:
        return api_key[:4] + "****"
    return api_key[:4] + "****" + api_key[-4:]


# 日志脱敏：把疑似密钥/token 的内容替换掉。
_REDACT_PATTERNS = [
    re.compile(r"urn_[A-Za-z0-9_\-]{8,}"),
    re.compile(r"by_jwt\s*[:=]\s*['\"]?[A-Za-z0-9_\-\.]{16,}"),
    re.compile(r"(Authorization:\s*Bearer\s+)\S+", re.IGNORECASE),
    re.compile(r"(Proxy-Authorization:\s*Basic\s+)\S+", re.IGNORECASE),
    re.compile(r"(api[_-]?key\s*[:=]\s*['\"]?)[^'\"\s,}]{8,}", re.IGNORECASE),
]


def redact(text: str, extra_secrets=()) -> str:
    """把文本里的密钥类内容替换为 [REDACTED]。日志输出前必须过一遍。"""
    if not text:
        return text
    out = str(text)
    for secret in extra_secrets:
        if secret and len(secret) >= 8 and secret in out:
            out = out.replace(secret, "[REDACTED]")
    for pattern in _REDACT_PATTERNS:
        out = pattern.sub(lambda m: m.group(1) + "[REDACTED]" if m.lastindex else "[REDACTED]", out)
    return out


# ---------- 登录密码（服务器模式，标准库 PBKDF2） ----------

def hash_password(password: str) -> str:
    """密码哈希：pbkdf2_sha256$迭代次数$盐$哈希（均为 base64），只存这个。"""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, config.PASSWORD_ITERATIONS
    )
    return (
        f"pbkdf2_sha256${config.PASSWORD_ITERATIONS}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(dk).decode('ascii')}"
    )


def verify_password(password: str, stored: str) -> bool:
    """校验密码（恒定时间比较）。格式不对或校验失败都返回 False。"""
    try:
        _, iters, salt_b64, hash_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(iters)
        )
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


# ---------- 会话令牌与一次性设置令牌 ----------

def new_session_token() -> str:
    """会话令牌明文（只发给浏览器一次，数据库里只存它的哈希）。"""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """令牌的 SHA-256 哈希：数据库里存这个，泄露了也推不出令牌。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_setup_token = {"hash": None, "expires_at": 0.0}
_setup_lock = threading.RLock()


def create_setup_token(ttl_seconds=None) -> str:
    """生成一次性设置密码的令牌（默认 15 分钟有效，仅首次启动未设密码时用）。"""
    token = secrets.token_urlsafe(24)
    with _setup_lock:
        _setup_token["hash"] = hash_token(token)
        ttl = ttl_seconds if ttl_seconds is not None else config.SETUP_TOKEN_TTL_SECONDS
        _setup_token["expires_at"] = time.time() + ttl
    return token


def check_setup_token(token: str) -> bool:
    """检查设置令牌是否有效（不消耗，用于 GET /setup 页面）。"""
    with _setup_lock:
        if not _setup_token["hash"]:
            return False
        if time.time() > _setup_token["expires_at"]:
            return False
        return hmac.compare_digest(hash_token(token), _setup_token["hash"])


def verify_setup_token(token: str) -> bool:
    """校验并消耗设置令牌（一次性，用过即作废）。"""
    with _setup_lock:
        if not check_setup_token(token):
            return False
        _setup_token["hash"] = None
        _setup_token["expires_at"] = 0.0
        return True


# ---------- 主密钥与 Fernet（服务器模式） ----------

def ensure_master_key() -> Path:
    """确保主密钥文件存在：首次启动生成 32 字节随机主密钥，0600 权限。
    返回文件路径（绝不把密钥值写进日志）。"""
    key_path = config.MASTER_KEY_PATH
    config.ensure_data_dir()
    if not key_path.exists():
        key_path.write_bytes(secrets.token_bytes(32))
        try:
            key_path.chmod(0o600)
        except OSError:
            pass
    return key_path


def _get_server_fernet() -> Fernet:
    """服务器模式的 Fernet：密钥由主密钥 SHA-256 派生。"""
    global _server_fernet
    if _server_fernet is not None:
        return _server_fernet
    master = ensure_master_key().read_bytes()
    fernet_key = base64.urlsafe_b64encode(hashlib.sha256(master).digest())
    _server_fernet = Fernet(fernet_key)
    return _server_fernet


def encrypt_with_master_key(plaintext: str) -> str:
    """用主密钥加密（服务器模式存 API Key 用）。"""
    return _get_server_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_with_master_key(ciphertext: str) -> str:
    """用主密钥解密。"""
    return _get_server_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")


# ---------- API Key 存储 ----------

def _get_fernet() -> Fernet:
    """加密文件用的 Fernet 实例。

    服务器模式用主密钥派生；本地模式用数据目录的 fernet.key（权限 600）。
    """
    if config.SERVER_MODE:
        return _get_server_fernet()
    global _fernet
    if _fernet is not None:
        return _fernet
    key_path = config.DATA_DIR / "fernet.key"
    config.ensure_data_dir()
    if key_path.exists():
        key = key_path.read_bytes()
    else:
        key = Fernet.generate_key()
        key_path.write_bytes(key)
        try:
            key_path.chmod(0o600)
        except OSError:
            pass
    _fernet = Fernet(key)
    return _fernet


def _file_store_path() -> Path:
    return config.SECRET_FILE


def _file_read_all() -> dict:
    path = _file_store_path()
    if not path.exists():
        return {}
    try:
        raw = _get_fernet().decrypt(path.read_bytes())
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def _file_write_all(data: dict) -> None:
    config.ensure_data_dir()
    path = _file_store_path()
    path.write_bytes(_get_fernet().encrypt(json.dumps(data).encode("utf-8")))
    try:
        path.chmod(0o600)
    except OSError:
        pass


def store_secret(name: str, value: str) -> None:
    """保存一条密钥。本地模式优先密钥环，失败则写加密文件；
    服务器模式直接写主密钥加密的加密文件（不碰密钥环）。"""
    with _lock:
        _secrets_cache[name] = value
        if not config.SERVER_MODE:
            try:
                import keyring

                keyring.set_password(_SERVICE, name, value)
                return
            except Exception:
                pass
        data = _file_read_all()
        data[name] = value
        _file_write_all(data)


def get_secret(name: str) -> str | None:
    """读取一条密钥。先查缓存，再查密钥环（仅本地模式），最后查加密文件。"""
    with _lock:
        if name in _secrets_cache:
            return _secrets_cache[name]
        if not config.SERVER_MODE:
            try:
                import keyring

                value = keyring.get_password(_SERVICE, name)
                if value:
                    _secrets_cache[name] = value
                    return value
            except Exception:
                pass
        value = _file_read_all().get(name)
        if value:
            _secrets_cache[name] = value
        return value


def delete_secret(name: str) -> None:
    """删除一条密钥。"""
    with _lock:
        _secrets_cache.pop(name, None)
        if not config.SERVER_MODE:
            try:
                import keyring

                keyring.delete_password(_SERVICE, name)
            except Exception:
                pass
        data = _file_read_all()
        if name in data:
            del data[name]
            _file_write_all(data)


def basic_auth_header(token: str) -> str:
    """代理认证头：用户名是 token，密码随意填 x。代理不返回 407 质询，
    必须抢先发送，否则直接断开。"""
    raw = f"{token}:x".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")
