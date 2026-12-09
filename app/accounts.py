"""添加账号的共用逻辑：管理网页（/api/accounts）和手机页面（/agent/accounts）都走这里。

- 先查账号上限，再调 URnetwork，超限时不会白白生成 API Key。
- 授权码在服务端换成 API Key 后加密保存；API Key 不会返回给浏览器。
"""
from . import config, security
from .urclient import URClient, URNetworkError  # noqa: F401  (测试会替换 URClient)


class AccountLimitError(ValueError):
    """已达到账号上限。"""


def check_limit(store):
    existing = len(store.list_accounts())
    if existing >= config.MAX_ACCOUNTS:
        raise AccountLimitError(
            f"已达到账号上限（{config.MAX_ACCOUNTS} 个）。{config.MULTI_ACCOUNT_NOTICE}")
    return existing


def api_key_from_code(auth_code: str) -> str:
    auth_code = (auth_code or "").strip()
    if not auth_code:
        raise ValueError("请填写授权码")
    jwt = URClient.code_login(auth_code)
    return URClient.create_api_key(jwt, name="URFilter")


def add_with_api_key(store, api_key: str, existing: int) -> dict:
    """用 API Key 添加账号，返回 {account_id, notice}。调用前要先 check_limit。"""
    api_key = (api_key or "").strip()
    if not api_key:
        raise ValueError("请填写 API Key")
    client = URClient(api_key)
    user = client.get_user()
    proxies_info = client.get_proxies()
    account_id = store.add_account(
        label=store.next_account_label(),
        user_id=user.get("user_id"),
        email_masked=security.mask_email(user.get("email") or ""),
        network_name=user.get("network_name"),
        plan_pro=proxies_info.get("plan_pro", False),
    )
    security.store_secret(f"account:{account_id}:api_key", api_key)
    return {
        "account_id": account_id,
        "notice": config.MULTI_ACCOUNT_NOTICE if existing + 1 > 1 else None,
    }
