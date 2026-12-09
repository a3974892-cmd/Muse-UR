"""提供商缓存与批量挂机识别、排序。

缓存规则（勾选“跳过已用”时生效；不勾选则完全不看缓存）：
- 机房 / 高风险 / 黑名单：跳过 7 天
- 运营商不符：跳过 7 天（按本次条件判断）
- 死节点：6 小时
- 不稳定 / 网站未过：24 小时
- 已合格过的：也跳过（30 天）
批量挂机识别：提供商 client_id 前 7 位相同（约同一时间段注册）且扎堆
>= 6 个的排到最后；同一批次坏了 2 个且没有合格的，剩下的整批跳过。
排序：非扎堆批次 > 运营商覆盖区 > tier 小 > 带宽大。
reputation_failed_names 非空的提供商直接跳过（已被网站拒绝过）。
"""

# 结论 -> 跳过时长（秒）。
TTL_SECONDS = {
    "datacenter": 7 * 24 * 3600,
    "high_risk": 7 * 24 * 3600,
    "blacklist": 7 * 24 * 3600,
    "isp_mismatch": 7 * 24 * 3600,
    "dead": 6 * 3600,
    "unstable": 24 * 3600,
    "detector_failed": 24 * 3600,
    "qualified": 30 * 24 * 3600,
}

CROWD_SIZE = 6          # 同一批次扎堆 >= 6 个算批量挂机
BAD_BATCH_LIMIT = 2     # 同一批次坏了 2 个且无合格，整批跳过


def batch_prefix(client_id: str) -> str:
    return (client_id or "")[:7]


class BatchTracker:
    """批次状态：记录每批坏了几个、合格了几个。"""

    def __init__(self):
        self._bad = {}
        self._qualified = {}

    def mark_bad(self, client_id: str):
        prefix = batch_prefix(client_id)
        self._bad[prefix] = self._bad.get(prefix, 0) + 1

    def mark_qualified(self, client_id: str):
        prefix = batch_prefix(client_id)
        self._qualified[prefix] = self._qualified.get(prefix, 0) + 1

    def is_bad_batch(self, client_id: str) -> bool:
        prefix = batch_prefix(client_id)
        return self._bad.get(prefix, 0) >= BAD_BATCH_LIMIT and self._qualified.get(prefix, 0) == 0

    def bad_count(self, client_id: str) -> int:
        return self._bad.get(batch_prefix(client_id), 0)


class ProviderCache:
    """提供商结论缓存（SQLite 后端）。"""

    def __init__(self, store, skip_used: bool = True):
        self.store = store
        self.skip_used = skip_used

    def lookup(self, provider_client_id: str):
        """返回缓存的结论 dict，未命中或已过期返回 None。
        不勾选“跳过已用”时永远返回 None。"""
        if not self.skip_used:
            return None
        return self.store.get_cache(provider_client_id)

    def record(self, provider_client_id: str, country_code: str, verdict: str, reason: str = ""):
        ttl = TTL_SECONDS.get(verdict, 24 * 3600)
        self.store.set_cache(provider_client_id, country_code, verdict, reason, ttl)

    def should_skip(self, provider_client_id: str):
        """返回 (是否跳过, 原因）。"""
        entry = self.lookup(provider_client_id)
        if entry is None:
            return False, ""
        return True, f"缓存跳过：{entry['verdict']}（{entry.get('reason') or ''}）"


def filter_and_sort_providers(providers, country_code, region=None, isp_name=None,
                              cache=None, batch_tracker=None):
    """过滤 + 排序候选提供商。
    1. 跳过 reputation_failed_names 非空的。
    2. 跳过缓存命中的（勾选“跳过已用”时）。
    3. 跳过坏批次剩余的。
    4. 排序：非扎堆 > 运营商覆盖区 > tier 小 > 带宽大。"""
    from .isp import isp_region_score

    counts = {}
    for p in providers:
        prefix = batch_prefix(p.get("client_id") or "")
        counts[prefix] = counts.get(prefix, 0) + 1

    kept = []
    for p in providers:
        client_id = p.get("client_id") or ""
        if p.get("reputation_failed_names"):
            continue
        if cache is not None:
            skip, _reason = cache.should_skip(client_id)
            if skip:
                continue
        if batch_tracker is not None and batch_tracker.is_bad_batch(client_id):
            continue
        kept.append(p)

    def sort_key(p):
        prefix = batch_prefix(p.get("client_id") or "")
        crowded = 1 if counts.get(prefix, 0) >= CROWD_SIZE else 0
        region_score = isp_region_score(isp_name, p.get("region"), country_code)
        tier = p.get("tier")
        tier = tier if isinstance(tier, (int, float)) else 999
        bandwidth = p.get("estimated_bytes_per_second") or 0
        # crowded 越小越好；region_score 越大越好；tier 越小越好；带宽越大越好。
        return (crowded, -region_score, tier, -bandwidth)

    kept.sort(key=sort_key)
    return kept


def ttl_for_verdict(verdict: str) -> int:
    return TTL_SECONDS.get(verdict, 24 * 3600)


def verdict_expiry_text(verdict: str) -> str:
    ttl = TTL_SECONDS.get(verdict, 24 * 3600)
    if ttl >= 24 * 3600:
        return f"{ttl // (24 * 3600)} 天"
    return f"{ttl // 3600} 小时"
