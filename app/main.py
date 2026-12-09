"""入口：建 FastAPI 应用、启动时清理残留“测试中”代理、读回各账号在用代理。

本地模式：只监听 127.0.0.1:18789，启动日志打印访问地址。
服务器模式（--server）：一个进程同时监听两个本机端口——
127.0.0.1:18789（完整应用，只给内网 tailscale serve 用）和
127.0.0.1:18790（只注册 /agent/* 和 /s/*，给 funnel 8443 用），
共享同一个 engine/store 实例；对外通过 tailscale serve 走
https://<机器名>.<tailnet>.ts.net 访问；登录用密码 + 会话 Cookie；
首次启动未设密码时在日志里打一次性设置链接。
退出（Ctrl+C 或界面“退出”按钮，本地模式）时先清理未确认代理再结束进程。
"""
import argparse
import getpass
import logging
import signal
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

import uvicorn

from . import config
from .api import build_app
from .engine import Engine
from .store import Store
from .urclient import URClient

HOUSEKEEPING_INTERVAL_SECONDS = 6 * 3600


def setup_logging() -> logging.Logger:
    """日志：控制台 + 轮转文件（2×5MB，总共最多 10MB）。"""
    logger = logging.getLogger("urfilter")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        try:
            fh = RotatingFileHandler(
                str(config.DATA_DIR / "urfilter.log"),
                maxBytes=5 * 1024 * 1024, backupCount=1, encoding="utf-8",
            )
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(fh)
        except OSError:
            pass
    return logger


def start_housekeeping(store: Store, logger: logging.Logger) -> None:
    """后台线程：每 6 小时清理一次 SQLite 旧记录（过期会话、30 天前筛选记录、
    过期缓存、30 天前登录尝试记录）。"""

    def _run():
        while True:
            time.sleep(HOUSEKEEPING_INTERVAL_SECONDS)
            try:
                counts = store.cleanup_old_records()
                logger.info("定期清理完成：%s", counts)
            except Exception as exc:
                logger.warning("定期清理失败：%s", exc)

    thread = threading.Thread(target=_run, daemon=True, name="housekeeping")
    thread.start()


def refresh_saved_proxies(store: Store):
    """重启后读回各账号仍在用的代理，直接显示在主界面。"""
    from .security import get_secret

    for account in store.list_accounts():
        api_key = get_secret(f"account:{account['id']}:api_key")
        if not api_key:
            continue
        try:
            info = URClient(api_key).get_proxies()
        except Exception as exc:
            print(f"[警告] {account['label']} 读取代理列表失败：{exc}")
            continue
        for entry in info["proxies"]:
            proxy_client = entry.get("proxy_client") or {}
            client_id = entry.get("client_id") or proxy_client.get("client_id")
            if not client_id:
                continue
            existing = store.get_proxy(client_id)
            if existing is None:
                store.add_proxy(
                    account["id"], client_id,
                    proxy_client.get("provider_client_id"),
                    proxy_client.get("proxy_host") or entry.get("proxy_host"),
                    proxy_client.get("http_proxy_port") or entry.get("http_proxy_port"),
                    proxy_client.get("https_proxy_port") or entry.get("https_proxy_port"),
                )
                store.update_proxy(client_id, status="qualified")
            elif existing["status"] == "testing":
                # 上次残留的 testing 代理由 cleanup_stale_testing 处理，这里不动。
                pass


def _set_password_interactive(store: Store, force: bool = False) -> int:
    """交互式设置登录密码（安装脚本用）。已有密码时不覆盖，除非 --force。"""
    from . import security

    if store.has_password() and not force:
        print("登录密码已设置。如需修改，请登录后在界面里改密码。")
        return 0
    if store.has_password():
        print("注意：将覆盖已有的登录密码（旧会话全部失效）。")
    password = getpass.getpass("设置登录密码（至少 8 位）：")
    confirm = getpass.getpass("再输入一次：")
    if password != confirm:
        print("两次输入不一致，未设置。")
        return 2
    if len(password) < config.PASSWORD_MIN_LENGTH:
        print(f"密码至少 {config.PASSWORD_MIN_LENGTH} 位，未设置。")
        return 2
    store.set_password_hash(security.hash_password(password))
    print("登录密码已设置。")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="urfilter", description="URFilter 住宅 IP 自动筛选工具")
    parser.add_argument("--server", action="store_true",
                        help="服务器模式：登录密码 + 会话 Cookie，不自动开浏览器")
    parser.add_argument("--port", type=int, default=None, help="监听端口，默认 18789")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认按系统约定）")
    parser.add_argument("--host", default=None,
                        help="本地模式监听地址（默认 127.0.0.1）；服务器模式固定 127.0.0.1")
    parser.add_argument("--public-url", default=None,
                        help="公开访问地址，如 https://vps.tailnet.ts.net（服务器模式订阅地址用）")
    parser.add_argument("--set-password", action="store_true",
                        help="交互式设置登录密码后退出（安装脚本用）")
    parser.add_argument("--force", action="store_true",
                        help="与 --set-password 连用：覆盖已有密码")
    parser.add_argument("--clear-cache-reason", default=None, metavar="VERDICT",
                        help="维护命令：删除 provider_cache 里被误写的记录"
                             "（verdict 等于该值且 reason 以“建代理失败”开头，"
                             "或 reason 本身等于该值），打印删除条数后退出。"
                             "例如 --clear-cache-reason detector_failed")
    parser.add_argument("--clear-cache-reason-prefix", default=None, metavar="PREFIX",
                        help="维护命令：删除 provider_cache 里 reason 以该前缀开头的"
                             "全部记录，打印删除条数后退出。"
                             "例如 --clear-cache-reason-prefix \"国家不符\"")
    parser.add_argument("--create-agent-token", action="store_true",
                        help="生成一个 Agent 令牌（/agent/* 接口用）：只在终端显示一次，"
                             "数据库只存哈希；生成后旧令牌立即失效。完成后退出。")
    parser.add_argument("--revoke-agent-token", action="store_true",
                        help="作废全部 Agent 令牌（旧令牌立即失效），打印作废数量后退出。")
    parser.add_argument("--allow-origin", default=None, metavar="ORIGIN",
                        help="允许某个网页（如 Muse 空间 https://xxx.metaaivm.com）跨域调用 /agent/："
                             "写入数据目录的 urfilter.conf，需要重启服务生效。")
    parser.add_argument("--ensure-agent-token", action="store_true",
                        help="安装脚本用：还没有可用令牌时生成一个并显示；已有令牌时不动它"
                             "（重复安装不会让手机上的令牌失效）。完成后退出。")
    args = parser.parse_args(argv)

    config.apply_overrides(
        data_dir=args.data_dir, port=args.port,
        server_mode=args.server, public_url=args.public_url,
    )
    config.ensure_data_dir()
    config.load_server_config()
    logger = setup_logging()
    store = Store()

    if args.clear_cache_reason:
        n = store.clear_cache_reason(args.clear_cache_reason)
        print(f"已删除 provider_cache 里 {n} 条误写记录"
              f"（verdict 或 reason 为 {args.clear_cache_reason}，且 reason 以“建代理失败”开头）")
        return 0

    if args.clear_cache_reason_prefix:
        n = store.clear_cache_reason_prefix(args.clear_cache_reason_prefix)
        print(f"已删除 provider_cache 里 {n} 条记录"
              f"（reason 以“{args.clear_cache_reason_prefix}”开头）")
        return 0

    if args.create_agent_token:
        from .agent import hash_agent_token, new_agent_token_value

        store.revoke_agent_tokens()
        token = new_agent_token_value()
        store.create_agent_token(hash_agent_token(token))
        print("Agent 令牌已生成（只显示一次，请立即复制保存；数据库里只存哈希，"
              "丢失后只能重新生成）：")
        print(token)
        print("在手机页面的设置里填这个令牌；旧令牌（如果有）已立即失效。")
        return 0

    if args.allow_origin:
        try:
            origins = config.add_cors_origin(args.allow_origin)
        except ValueError as exc:
            print(f"错误：{exc}")
            return 2
        print("已允许以下网页调用接口（重启服务后生效）：")
        for o in origins:
            print("  " + o)
        return 0

    if args.ensure_agent_token:
        from .agent import hash_agent_token, new_agent_token_value

        if store.get_active_agent_token_hashes():
            print("已有可用的令牌，保持不变。忘记了令牌可以用 --create-agent-token 重新生成"
                  "（旧令牌会失效）。")
            return 0
        token = new_agent_token_value()
        store.create_agent_token(hash_agent_token(token))
        print("令牌（只显示这一次，请立即复制保存，不要发给任何人）：")
        print("")
        print("    " + token)
        print("")
        return 0

    if args.revoke_agent_token:
        n = store.revoke_agent_tokens()
        print(f"已作废 {n} 个 Agent 令牌（旧令牌立即失效）。")
        return 0

    if args.set_password:
        return _set_password_interactive(store, force=args.force)

    engine = Engine(store)
    # 启动时自动删除上次残留的“测试中”代理。
    engine.cleanup_stale_testing()
    refresh_saved_proxies(store)
    try:
        counts = store.cleanup_old_records()
        logger.info("启动清理旧记录：%s", counts)
    except Exception as exc:
        logger.warning("启动清理旧记录失败：%s", exc)
    start_housekeeping(store, logger)

    def _handle_signal(signum, frame):
        print("\n正在清理未确认代理后退出…")
        try:
            engine.stop()
        except Exception:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    if config.SERVER_MODE:
        from . import security

        security.ensure_master_key()
        base = config.resolve_public_url()
        if not store.has_password():
            token = security.create_setup_token()
            print("首次启动：还没有设置登录密码。")
            print(f"设置链接（15 分钟内有效）：http://127.0.0.1:{config.PORT}/setup?token={token}")
            if base != f"http://127.0.0.1:{config.PORT}":
                print(f"也可以用公开地址打开：{base}/setup?token={token}")
            print("设置好密码后请妥善保管；忘记密码可用 --set-password --force 重设。")
            logger.info("首次启动，未设登录密码，已生成一次性设置链接")
        print("URFilter 已启动（服务器模式）")
        print(f"服务只监听 127.0.0.1:{config.PORT}，请通过 tailscale serve 访问：{base}")
        print(f"Agent 接口另监听 127.0.0.1:{config.AGENT_PORT}（仅 /agent/* + /s/*）")
        print(f"Funnel 走 {config.FUNNEL_PORT} 端口指向 {config.AGENT_PORT}；"
              "443 只给 tailscale serve（内网整站），绝不开 funnel。")
        if base.startswith("http://127.0.0.1"):
            print("注意：未能确定 ts.net 公开地址，订阅地址将用 127.0.0.1 生成；"
                  "请设置 URFILTER_PUBLIC_URL 或确认 tailscaled 正常运行。")
            logger.warning("未能确定 ts.net 公开地址，订阅地址用 127.0.0.1 回退值")
    else:
        print("URFilter 已启动")
        print(f"浏览器打开 http://{config.HOST}:{config.PORT}/")
        print("服务只监听本地回环地址，接口带随机密钥；按 Ctrl+C 退出。")

    if config.SERVER_MODE:
        # 服务器模式：一个 uvicorn 进程同时监听 18789（完整应用）和
        # 18790（仅 /agent/* + /s/*），共享同一个 engine/store 实例。
        # 分流靠 ASGI scope["server"]（uvicorn 从接受连接的 socket 上取
        # 本地地址），见 app.api.build_dispatch_app。
        from .api import build_agent_app, build_dispatch_app

        full_app = build_app(store, engine)
        agent_app = build_agent_app(store, engine)
        dispatch = build_dispatch_app(full_app, agent_app)
        sockets = [_bind_socket(config.PORT), _bind_socket(config.AGENT_PORT)]
        uv_config = uvicorn.Config(dispatch, host="127.0.0.1", port=config.PORT,
                                   log_level="info", workers=1, loop="asyncio", http="h11")
        uvicorn.Server(uv_config).run(sockets=sockets)
    else:
        app = build_app(store, engine)
        uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="info",
                    workers=1, loop="asyncio", http="h11")
    return 0


def _bind_socket(port: int):
    """预绑定一个 127.0.0.1 监听 socket（供 uvicorn 一个进程同时监听两个端口）。"""
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(128)
    return sock


if __name__ == "__main__":
    sys.exit(main())
