"""筛选引擎：多账号并行、共用候选队列、协调线程、主动控速、残留清理。

流程（单个候选）：
1. 建代理（固定模式取下一个候选提供商；建完立刻在数据库记为“测试中”）。
2. 首测出口（8 秒超时即死节点）。
3. 已知机房 IP 直接淘汰。
4. ip-api：hosting / 机房关键词 / 国家不符 / 运营商不符 -> 淘汰。
5. 再测 2 次出口：IP 变了 = 轮换，失败多 = 不稳定 -> 淘汰；3 次平均耗时即延迟。
6. 依次查用户选择的检测网站，按条件判断。
7. 全部通过后等待 N 秒，再测 3 次出口，IP 不变才算合格。
8. 不合格：删除代理，写入记录和提供商缓存。
"""
import queue
import threading
import time
import uuid
from collections import deque

from . import config
from .cache import BatchTracker, ProviderCache, filter_and_sort_providers
from .detectors import check_ipapi, check_ippure_via_proxy, check_ping0, check_proxycheck, check_scamalytics, evaluate, max_risk_score
from .isp import contains_datacenter_keyword, match_isp
from .probe import ProbeError, probe_exit_ip
from .security import mask_token, redact
from .store import Store
from .urclient import URClient, URNetworkError

# 套餐：免费 1 个代理、每分钟最多建 5 个；Pro 20 个、每分钟 20 个。
PLAN_SLOTS = {False: 1, True: 20}
PLAN_PER_MINUTE = {False: 5, True: 20}

DEFAULT_CONFIG = {
    "country_location_id": "",
    "country_code": "",
    "region": "",
    "isps": [],
    "detectors": ["ipapi", "ippure", "scamalytics"],
    "require_residential": True,
    "require_native": False,
    "require_clean_blacklist": True,
    "require_not_proxy": True,
    "fraud_max": 25,
    "latency_max_ms": 3000,
    "mode": "fixed",
    "max_attempts": 50,
    "confirm_wait_sec": 20,
    "skip_used": True,
}

# 淘汰原因细分键（stats["by_verdict"] 的固定键，空间统计条按此显示）。
VERDICT_KEYS = ("dead", "datacenter", "high_risk", "blacklist",
                "isp_mismatch", "unstable", "detector_failed", "country_mismatch")


def _fresh_stats():
    """新的统计：attempts/qualified/rejected + 按淘汰原因细分的 by_verdict。"""
    stats = {"attempts": 0, "qualified": 0, "rejected": 0}
    stats["by_verdict"] = {key: 0 for key in VERDICT_KEYS}
    return stats


# 检测函数表：可注入假实现做测试。
DEFAULT_DETECTORS = {
    "ipapi": lambda ip: check_ipapi(ip),
    "ippure": lambda proxy: check_ippure_via_proxy(proxy["host"], proxy["port"], proxy["token"]),
    "scamalytics": lambda ip: check_scamalytics(ip),
    "proxycheck": lambda ip: check_proxycheck(ip),
    "ping0": lambda ip: check_ping0(ip),
}


class Engine:
    def __init__(self, store: Store, log_callback=None,
                 client_factory=None, probe_fn=None, detector_fns=None):
        self.store = store
        self.log_callback = log_callback
        self.client_factory = client_factory or (lambda api_key: URClient(api_key))
        self.probe_fn = probe_fn or probe_exit_ip
        self.detector_fns = detector_fns or dict(DEFAULT_DETECTORS)
        self.running = False
        self.paused = False
        self.prompt = None
        self.stats = _fresh_stats()
        self.run_id = None
        self.started_at = None
        self.ended_at = None
        self.config = {}
        self.results = []
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._prompt_event = threading.Event()
        self._prompt_decision = None
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._fill_done = False
        self._batch_tracker = BatchTracker()
        self._last_create = {}
        self._log_history = deque(maxlen=200)
        self._log_seq = 0
        self._threads = []
        self._latest_qualified = None
        # 槽位服务端快照缓存：/agent/runs/current 每 3 秒轮询一次，缓存 30 秒，
        # 避免每次都调 URnetwork 的 get_proxies；建/删代理后主动失效。
        self._slots_cache = {}
        self.slots_cache_ttl = 30
        # 推送钩子（由 create_app 接上 PushNotifier；默认 None = 不推送）。
        # on_qualified(result)、on_prompt(prompt)、on_run_end(stats, elapsed_sec)。
        self.on_qualified = None
        self.on_prompt = None
        self.on_run_end = None

    def _notify(self, hook, *args):
        """调推送钩子：失败只记日志，绝不能中断筛选流程。"""
        if hook is None:
            return
        try:
            hook(*args)
        except Exception as exc:
            self.log("warn", f"推送钩子失败：{type(exc).__name__}")

    # -- 日志 --
    def log(self, level: str, msg: str):
        with self._lock:
            self._log_seq += 1
            entry = {"type": "log", "level": level, "msg": redact(msg),
                     "time": time.time(), "seq": self._log_seq}
        self._log_history.append(entry)
        if self.log_callback:
            try:
                self.log_callback(entry)
            except Exception:
                pass

    def recent_logs(self):
        return list(self._log_history)

    def clear_logs(self):
        """清空日志历史（内存缓冲）。清空后 SSE 重连不再重放旧日志，
        之后的新日志正常记录和推送。"""
        with self._lock:
            self._log_history.clear()
        self.log("info", "日志已清空")

    def emit(self, event: dict):
        if self.log_callback:
            try:
                self.log_callback(event)
            except Exception:
                pass

    # -- 账号与客户端 --
    def _clients(self):
        """返回参与筛选的账号列表，每项含 account 行、api_key、client。"""
        out = []
        for account in self.store.list_accounts():
            if not account.get("enabled"):
                continue
            from .security import get_secret

            api_key = get_secret(f"account:{account['id']}:api_key")
            if not api_key:
                self.log("warn", f"{account['label']} 没有保存的 API Key，已跳过")
                continue
            out.append({
                "account": account,
                "api_key": api_key,
                "client": self.client_factory(api_key),
                "plan_pro": bool(account.get("plan_pro")),
            })
        return out

    def slots_for(self, plan_pro: bool) -> int:
        return PLAN_SLOTS[bool(plan_pro)]

    def used_slots(self, account_id: int) -> int:
        rows = self.store.list_proxies()
        return sum(1 for r in rows
                   if r["account_id"] == account_id and r["status"] in ("testing", "qualified"))

    def server_used_slots(self, item):
        """某账号在 URnetwork 服务端的已用槽位数（30 秒缓存）。

        缓存只影响读路径（空间轮询看槽位）；建/删代理后由
        invalidate_slots_cache 主动失效。接口失败按 0 处理，同样缓存
        30 秒，避免失败时仍被高频轮询。"""
        account_id = item["account"]["id"]
        now = time.time()
        cached = self._slots_cache.get(account_id)
        if cached and now - cached[0] < self.slots_cache_ttl:
            return cached[1]
        try:
            used = len(item["client"].get_proxies().get("proxies") or [])
        except Exception:
            used = 0
        self._slots_cache[account_id] = (now, used)
        return used

    def invalidate_slots_cache(self, account_id=None):
        """建/删代理后失效槽位缓存：不传账号 = 全部失效。"""
        if account_id is None:
            self._slots_cache.clear()
        else:
            self._slots_cache.pop(account_id, None)

    def all_slots_full(self, clients) -> bool:
        for item in clients:
            account = item["account"]
            # 实际占用取本工具数据库与服务端快照的最大值：服务端快照含其他
            # 工具建的代理，数据库含本次已建的代理。
            used = max(self.used_slots(account["id"]), item.get("server_used_slots", 0))
            if used < self.slots_for(item["plan_pro"]):
                return False
        return len(clients) > 0

    # -- 每日尝试次数（config.DAILY_ATTEMPT_LIMIT，0 = 不限制） --
    @staticmethod
    def beijing_day() -> str:
        """北京时间的日期（限额每天 0 点重置），不依赖服务器时区设置。"""
        return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))

    @staticmethod
    def daily_key(account) -> str:
        """按 URnetwork 用户计数：删掉账号再加回来不会重置额度。"""
        uid = account.get("user_id")
        return f"ur:{uid}" if uid else f"acc:{account['id']}"

    def daily_remaining(self, account):
        """今天还剩几次；不限制时返回 None。"""
        limit = config.DAILY_ATTEMPT_LIMIT
        if limit <= 0:
            return None
        used = self.store.daily_attempt_count(self.daily_key(account), self.beijing_day())
        return max(0, limit - used)

    def _daily_exhausted_message(self, label):
        return (f"{label} 今天的 {config.DAILY_ATTEMPT_LIMIT} 次尝试已用完，北京时间 0 点重置"
                "（每日限额用来避免大量请求从同一出口 IP 发往 URnetwork）")

    def _check_slots(self, clients):
        """开始筛选前按 /network/proxies 的实际代理数检查槽位（含其他工具
        建的代理，不只看本工具数据库）。槽位已满的账号直接提示，不参与
        本次筛选；返回还有空槽的账号列表。"""
        available = []
        for item in clients:
            account = item["account"]
            total = self.slots_for(item["plan_pro"])
            try:
                proxies = item["client"].get_proxies().get("proxies", []) or []
            except Exception as exc:
                self.log("warn", f"{account['label']} 读取代理列表失败（URnetwork：{exc}），按空槽处理")
                available.append(item)
                continue
            used = len(proxies)
            item["server_used_slots"] = used
            if used >= total:
                self.log("warn", f"{account['label']} 的槽位已被占用（{used}/{total}）")
            else:
                available.append(item)
        return available

    # -- 残留清理 --
    def cleanup_stale_testing(self):
        """启动时删除上次残留的“测试中”代理（会占用免费账号唯一的槽位）。
        成功 -> deleted；接口失败 -> abandoned 并提示手动删除。"""
        testing = self.store.list_testing_proxies()
        if not testing:
            return 0
        self.log("warn", f"启动清理：发现 {len(testing)} 个上次残留的“测试中”代理")
        cleaned = 0
        for proxy in testing:
            account = self.store.get_account(proxy["account_id"])
            if account is None:
                self.store.update_proxy(proxy["client_id"], status="abandoned")
                continue
            from .security import get_secret

            api_key = get_secret(f"account:{account['id']}:api_key")
            if not api_key:
                self.store.update_proxy(proxy["client_id"], status="abandoned")
                continue
            try:
                self.client_factory(api_key).remove_client(proxy["client_id"])
                self.store.update_proxy(proxy["client_id"], status="deleted")
                cleaned += 1
            except Exception as exc:
                self.log("error", f"清理残留代理 {proxy['client_id']} 失败（URnetwork：{exc}），请手动删除")
                self.store.update_proxy(proxy["client_id"], status="abandoned")
        self.invalidate_slots_cache()
        self.log("info", f"启动清理完成：删除 {cleaned} 个，剩余残留请手动处理" if cleaned < len(testing)
                 else f"启动清理完成：删除 {cleaned} 个残留代理")
        return cleaned

    def cleanup_unconfirmed(self):
        """停止/退出时删除“已创建但还没确认合格”的代理。"""
        testing = self.store.list_testing_proxies()
        for proxy in testing:
            account = self.store.get_account(proxy["account_id"])
            if account is None:
                continue
            from .security import get_secret

            api_key = get_secret(f"account:{account['id']}:api_key")
            if not api_key:
                continue
            try:
                self.client_factory(api_key).remove_client(proxy["client_id"])
                self.store.update_proxy(proxy["client_id"], status="deleted")
                self.log("info", f"已删除未确认代理 {proxy['client_id']}")
            except Exception as exc:
                self.log("warn", f"删除未确认代理 {proxy['client_id']} 失败（URnetwork：{exc}）")
        self.invalidate_slots_cache()
        return len(testing)

    # -- 运行控制 --
    def start(self, cfg: dict):
        if self.running:
            raise RuntimeError("筛选已在运行")
        self.config = {**DEFAULT_CONFIG, **(cfg or {})}
        if not self.config.get("country_location_id"):
            raise ValueError("请先选择国家")
        if config.DAILY_ATTEMPT_LIMIT > 0:
            enabled = [a for a in self.store.list_accounts() if a.get("enabled")]
            if enabled and all(self.daily_remaining(a) == 0 for a in enabled):
                raise ValueError(f"今天的尝试次数已用完（每个账号每天 {config.DAILY_ATTEMPT_LIMIT} 次），"
                                 "北京时间 0 点重置")
        self.run_id = uuid.uuid4().hex[:12]
        self.stats = _fresh_stats()
        self.results = []
        self._stop_event.clear()
        self._pause_event.set()
        self._prompt_event.clear()
        self._prompt_decision = None
        self.prompt = None
        self.paused = False
        self.running = True
        self.started_at = time.time()
        self.ended_at = None
        self._fill_done = False
        self._batch_tracker = BatchTracker()
        thread = threading.Thread(target=self._coordinator, daemon=True, name="coordinator")
        thread.start()
        self._threads = [thread]
        self.log("info", f"开始筛选（run {self.run_id}）：{self.config['mode']} 模式，"
                         f"最多尝试 {self.config['max_attempts']} 次")
        return self.run_id

    def stop(self, keep_results=True):
        """随时停止并保留已有结果；清理未确认代理。"""
        if not self.running:
            return
        # 用时定格在停止这一刻（elapsed_seconds 不再继续走）。
        self.ended_at = time.time()
        self.log("info", "正在停止，清理未确认代理…")
        self._stop_event.set()
        self._pause_event.set()
        self._prompt_event.set()
        self.cleanup_unconfirmed()
        self.running = False
        self.paused = False
        self.prompt = None
        self.emit({"type": "state", "running": False})
        self.log("info", f"已停止：尝试 {self.stats['attempts']} 次，"
                         f"合格 {self.stats['qualified']} 个，淘汰 {self.stats['rejected']} 个")

    def answer_prompt(self, decision: str):
        """回答槽满提示：keep（保留并停止）或 drop（放弃最新这个，继续跑）。"""
        if not self.prompt:
            return False
        self._prompt_decision = decision
        self._prompt_event.set()
        return True

    def elapsed_seconds(self) -> float:
        if not self.started_at:
            return 0.0
        end = self.ended_at if self.ended_at is not None else time.time()
        return end - self.started_at

    # -- 协调线程 --
    def _coordinator(self):
        ran = False
        try:
            clients = self._clients()
            if not clients:
                self.log("error", "没有可用的账号：请先添加账号并开启“参与筛选”")
                self.running = False
                self.emit({"type": "state", "running": False})
                return
            if config.DAILY_ATTEMPT_LIMIT > 0:
                usable = []
                for item in clients:
                    if self.daily_remaining(item["account"]) == 0:
                        self.log("warn", self._daily_exhausted_message(item["account"]["label"]))
                    else:
                        usable.append(item)
                clients = usable
                if not clients:
                    self.log("error", f"今天的尝试次数已用完（每个账号每天 {config.DAILY_ATTEMPT_LIMIT} 次），"
                                      "北京时间 0 点重置")
                    self.running = False
                    self.emit({"type": "state", "running": False})
                    return
            clients = self._check_slots(clients)
            if not clients:
                self.log("error", "所有参与账号的槽位都已被占用")
                self.running = False
                self.emit({"type": "state", "running": False})
                return
            self._fill_queue(clients)
            workers = []
            for item in clients:
                t = threading.Thread(target=self._worker, args=(item,), daemon=True,
                                     name=f"worker-{item['account']['id']}")
                t.start()
                workers.append(t)
            monitor = threading.Thread(target=self._slot_monitor, args=(clients,), daemon=True,
                                       name="slot-monitor")
            monitor.start()
            ran = True
            for t in workers:
                t.join()
            # 等待未决的槽满提示被回答（用户也可用停止按钮结束）。
            while self.prompt is not None and not self._stop_event.is_set():
                self._prompt_event.wait(timeout=1.0)
            monitor.join(timeout=1)
        except Exception as exc:
            self.log("error", f"协调线程异常：{exc}")
        finally:
            # 自然结束也定格用时（已停止时 ended_at 已有值，不覆盖停止那一刻）。
            if self.ended_at is None:
                self.ended_at = time.time()
            if self.running:
                self.running = False
                self.emit({"type": "state", "running": False})
            self.log("info", f"筛选结束：尝试 {self.stats['attempts']} 次，"
                             f"合格 {self.stats['qualified']} 个，淘汰 {self.stats['rejected']} 个")
            if ran:
                self._notify(self.on_run_end, dict(self.stats), self.elapsed_seconds())

    def _fill_queue(self, clients):
        """枚举提供商并填入共用候选队列（固定模式；随机模式队列留空）。"""
        if self.config["mode"] == "random":
            self.log("info", "随机分配模式：不预先枚举提供商")
            self._fill_done = True
            return
        location_id = self.config["country_location_id"]
        country_code = self.config.get("country_code", "")
        region = self.config.get("region") or None
        isp_name = (self.config.get("isps") or [None])[0]
        cache = ProviderCache(self.store, skip_used=self.config["skip_used"])
        seen = set()
        exclude = []
        total = 0
        for _page in range(5):
            try:
                providers = clients[0]["client"].find_providers(location_id, exclude_client_ids=exclude)
            except Exception as exc:
                self.log("error", f"枚举提供商失败（URnetwork：{exc}）")
                break
            if not providers:
                break
            ordered = filter_and_sort_providers(
                providers, country_code, region=region, isp_name=isp_name,
                cache=cache, batch_tracker=self._batch_tracker)
            for p in ordered:
                if p["client_id"] in seen:
                    continue
                seen.add(p["client_id"])
                self._queue.put(p)
                total += 1
            exclude = list(seen)
            if len(providers) < 200:
                break
        self._fill_done = True
        self.log("info", f"候选提供商 {total} 个（已过滤声誉失败、缓存跳过与坏批次）")

    def _slot_monitor(self, clients):
        """协调：所有槽满了才问用户。"""
        while self.running and not self._stop_event.is_set():
            if self.stats["qualified"] > 0 and self.all_slots_full(clients) and self.prompt is None:
                total_slots = sum(self.slots_for(c["plan_pro"]) for c in clients)
                kind = "single" if total_slots <= 1 else "multi"
                if kind == "single":
                    message = "槽位已满：使用这个代理并停止，还是放弃它继续跑？"
                else:
                    message = "全部槽位已满：全部保留并停止，还是放弃最新这个继续跑？"
                self.prompt = {"kind": kind, "message": message}
                self.paused = True
                self._pause_event.clear()
                self.emit({"type": "prompt", "kind": kind, "message": message})
                self.log("warn", f"槽位已满，等待选择：{message}")
                self._notify(self.on_prompt, dict(self.prompt))
                self._prompt_event.wait()
                decision = self._prompt_decision
                self.prompt = None
                self.paused = False
                if decision == "drop":
                    self._drop_latest_qualified(clients)
                    self._prompt_event.clear()
                    self._prompt_decision = None
                    self._pause_event.set()
                    self.log("info", "已放弃最新合格代理，继续筛选")
                else:
                    self.log("info", "保留全部结果，停止筛选")
                    self.stop()
                    return
            time.sleep(0.5)

    def _drop_latest_qualified(self, clients):
        """放弃最新合格的代理：删服务端代理，删结果记录。"""
        target = self._latest_qualified
        if not target:
            return
        proxy_client_id = target.get("proxy_client_id")
        account_id = target.get("account_id")
        self.store.delete_result(target["id"])
        self.results = [r for r in self.results if r["id"] != target["id"]]
        with self._lock:
            self.stats["qualified"] = max(0, self.stats["qualified"] - 1)
        account = self.store.get_account(account_id) if account_id else None
        if account is not None:
            from .security import get_secret

            api_key = get_secret(f"account:{account['id']}:api_key")
            if api_key:
                try:
                    self.client_factory(api_key).remove_client(proxy_client_id)
                except Exception as exc:
                    self.log("warn", f"删除已放弃代理失败（URnetwork：{exc}）")
        self.store.update_proxy(proxy_client_id, status="deleted")
        self.invalidate_slots_cache(account_id)
        self._latest_qualified = self.results[-1] if self.results else None

    # -- 工作线程 --
    def _worker(self, item):
        account = item["account"]
        client = item["client"]
        label = account["label"]
        while self.running and not self._stop_event.is_set():
            if self.stats["attempts"] >= self.config["max_attempts"]:
                self.log("info", f"达到最多尝试次数 {self.config['max_attempts']}，停止")
                self.stop()
                return
            self._pause_event.wait()
            if self._stop_event.is_set():
                return
            provider = self._next_candidate()
            if provider is None:
                if self.config["mode"] == "random":
                    provider = {"client_id": None}
                elif self._fill_done and self._queue.empty():
                    if self.prompt is not None:
                        # 槽满提示未决：等用户回答，不要直接退出。
                        self._pause_event.wait()
                        if self._stop_event.is_set():
                            return
                        continue
                    self.log("info", f"{label}：候选队列已空，结束")
                    return
                else:
                    self.log("info", f"{label}：候选队列已空")
                    time.sleep(1)
                    if self._queue.empty() and self.stats["attempts"] > 0:
                        self.stop()
                        return
                    continue
            # 每日限额：查和扣在同一把锁里。用完了就把候选还回队列（其他账号还能用），
            # 只结束这个账号的工作线程。
            try:
                allowed = self.store.try_consume_daily_attempt(
                    self.daily_key(account), self.beijing_day(), config.DAILY_ATTEMPT_LIMIT)
            except Exception as exc:  # 数据库不可用：安全退出这个账号，不让线程崩掉
                self.log("error", f"{label} 读取每日次数失败（{type(exc).__name__}），停止这个账号")
                return
            if not allowed:
                if provider.get("client_id"):
                    self._queue.put(provider)
                self.log("warn", self._daily_exhausted_message(label))
                return
            try:
                self._run_candidate(item, provider)
            except Exception as exc:
                self.log("error", f"{label} 候选处理异常：{exc}")

    def _next_candidate(self):
        try:
            return self._queue.get(timeout=1)
        except queue.Empty:
            return None

    def _wait_rate_limit(self, plan_pro: bool, account_id: int):
        """主动控速：按每分钟创建额度提前等待，不要撞到频率限制再等。"""
        per_minute = PLAN_PER_MINUTE[bool(plan_pro)]
        interval = 60.0 / per_minute
        with self._lock:
            last = self._last_create.get(account_id, 0.0)
            wait = interval - (time.time() - last)
            if wait > 0:
                self._last_create[account_id] = time.time() + wait
            else:
                self._last_create[account_id] = time.time()
        if wait > 0:
            time.sleep(wait)

    # -- 单个候选 --
    def _run_candidate(self, item, provider):
        account = item["account"]
        client = item["client"]
        label = account["label"]
        provider_id = provider.get("client_id") if provider else None
        cache = ProviderCache(self.store, skip_used=self.config["skip_used"])
        country_code = self.config.get("country_code", "")
        with self._lock:
            self.stats["attempts"] += 1
            attempt_no = self.stats["attempts"]
        self.log("info", f"[{attempt_no}] {label} 尝试提供商 {provider_id or '随机'}")

        proxy = None
        client_id = None
        try:
            self._wait_rate_limit(item["plan_pro"], account["id"])
            if self.config["mode"] == "fixed" and provider_id:
                created = client.create_proxy(provider_client_id=provider_id)
            else:
                created = client.create_proxy(location_id=self.config["country_location_id"])
            client_id = created.get("client_id")
            host = created.get("proxy_host")
            http_port = created.get("http_proxy_port")
            token = created.get("auth_token")
            if not client_id or not host or not http_port or not token:
                raise URNetworkError("建代理返回缺少必要字段", kind="api")
            # 建完立刻记为“测试中”，崩溃残留也能在下次启动时清理。
            self.store.add_proxy(account["id"], client_id, provider_id, host, http_port,
                                 created.get("https_proxy_port"))
            self.invalidate_slots_cache(account["id"])
            proxy = {"host": host, "port": int(http_port), "token": token, "client_id": client_id}
        except URNetworkError as exc:
            if exc.kind == "slot_full":
                self.log("warn", f"{label} 槽位已满（URnetwork：{exc.message}）")
                self._pause_event.wait(timeout=2)
                return
            if exc.kind == "rate_limit":
                self.log("warn", f"{label} 创建频率受限，等待后继续（URnetwork：{exc.message}）")
                time.sleep(5)
                return
            # 建代理失败（服务端拒绝、字段缺失等）：不是提供商的问题，
            # 只记日志，不写提供商缓存、不记淘汰统计。
            self.log("error", f"{label} 建代理失败（URnetwork：{exc.message}）")
            return

        verdict, reason, detail = self._test_proxy(item, proxy, provider_id)
        if verdict == "qualified":
            self._qualify(item, proxy, provider_id, detail)
        else:
            self._reject_proxy(item, proxy, provider_id, country_code, cache, verdict, reason)
        self.emit({"type": "state", "running": self.running, "stats": dict(self.stats)})

    def _test_proxy(self, item, proxy, provider_id):
        """测一个代理。返回 (verdict, reason, detail)。
        verdict: qualified / dead / datacenter / isp_mismatch / high_risk /
        blacklist / unstable / detector_failed / country_mismatch。"""
        cfg = self.config
        host, port, token = proxy["host"], proxy["port"], proxy["token"]
        latencies = []
        try:
            ip, latency = self.probe_fn(host, port, token, timeout=config.EXIT_PROBE_TIMEOUT)
            latencies.append(latency)
        except (ProbeError, Exception) as exc:
            return "dead", f"首测出口失败（死节点）：{exc}", {}
        if ip in config.KNOWN_DATACENTER_IPS:
            return "datacenter", f"已知机房 IP：{ip}", {"ip": ip}

        # ip-api：基础，必选，最先查。
        try:
            ipapi = self.detector_fns["ipapi"](ip)
        except Exception as exc:
            ipapi = {"status": "error", "error": str(exc)}
        detail = {"ip": ip, "ipapi": ipapi}
        if ipapi.get("status") == "ok":
            if ipapi.get("hosting"):
                return "datacenter", "ip-api：机房 IP（hosting=true）", detail
            isp_text = " ".join(x for x in (ipapi.get("isp"), ipapi.get("org"), ipapi.get("asn")) if x)
            keyword = contains_datacenter_keyword(isp_text)
            if keyword:
                return "datacenter", f"运营商含机房关键词：{keyword}", detail
            if cfg.get("country_code") and ipapi.get("country_code"):
                if ipapi["country_code"].upper() != cfg["country_code"].upper():
                    return "country_mismatch", f"国家不符：{ipapi['country_code']}（要求 {cfg['country_code']}）", detail
            if cfg.get("isps") and not match_isp(ipapi.get("isp"), ipapi.get("org"),
                                                 ipapi.get("asn"), cfg["isps"]):
                return "isp_mismatch", f"运营商不符：{ipapi.get('isp')}", detail
        else:
            self.log("warn", f"ip-api 查询失败，跳过该项：{ipapi.get('error')}")

        # 再测 2 次出口：IP 变了 = 轮换，失败多 = 不稳定；3 次平均耗时即延迟。
        for _ in range(2):
            try:
                ip2, latency2 = self.probe_fn(host, port, token, timeout=config.EXIT_PROBE_TIMEOUT)
                latencies.append(latency2)
                if ip2 != ip:
                    return "unstable", f"出口轮换：{ip} -> {ip2}", detail
            except (ProbeError, Exception) as exc:
                return "unstable", f"出口不稳定：{exc}", detail
        latency_ms = sum(latencies) / len(latencies)
        detail["latency_ms"] = latency_ms
        if cfg.get("latency_max_ms") is not None and latency_ms > cfg["latency_max_ms"]:
            return "unstable", f"延迟超标：{latency_ms:.0f}ms（上限 {cfg['latency_max_ms']}ms）", detail

        # 依次查用户选择的检测网站。
        checks = {"ipapi": ipapi}
        for detector_id in cfg.get("detectors", []):
            if detector_id == "ipapi":
                continue
            fn = self.detector_fns.get(detector_id)
            if fn is None:
                continue
            try:
                if detector_id == "ippure":
                    result = fn(proxy)
                    if result.get("status") == "ok" and result.get("ip") and result["ip"] != ip:
                        return "unstable", f"IPPure 返回 IP 与出口不一致：{result['ip']}", detail
                else:
                    result = fn(ip)
            except Exception as exc:
                result = {"status": "error", "error": str(exc)}
            checks[detector_id] = result
            if result.get("status") == "error":
                self.log("warn", f"{detector_id} 查询失败，跳过该项：{result.get('error')}")
        detail["checks"] = checks

        criteria = {
            "require_residential": cfg.get("require_residential"),
            "require_native": cfg.get("require_native"),
            "require_clean_blacklist": cfg.get("require_clean_blacklist"),
            "require_not_proxy": cfg.get("require_not_proxy"),
            "fraud_max": cfg.get("fraud_max"),
            "latency_max_ms": cfg.get("latency_max_ms"),
            "latency_ms": latency_ms,
        }
        passed, failures = evaluate(checks, criteria)
        if not passed:
            worst = max_risk_score(checks)
            if any("黑名单" in f for f in failures):
                return "blacklist", "; ".join(failures), detail
            if any("纯净度" in f for f in failures):
                return "high_risk", "; ".join(failures), detail
            return "detector_failed", "; ".join(failures), detail
        detail["score"] = 100 - max_risk_score(checks)

        # 全部通过后等待 N 秒，再测 3 次出口，IP 不变才算合格。
        wait = cfg.get("confirm_wait_sec", 20)
        if cfg.get("mode") == "random" and wait < 300:
            wait = 300
        self.log("info", f"候选 {ip} 全部通过，等待 {wait} 秒确认稳定性…")
        deadline = time.time() + wait
        while time.time() < deadline:
            if self._stop_event.is_set():
                return "unstable", "确认等待期间已停止", detail
            time.sleep(min(1.0, deadline - time.time()))
        for _ in range(3):
            try:
                ip3, _ = self.probe_fn(host, port, token, timeout=config.EXIT_PROBE_TIMEOUT)
                if ip3 != ip:
                    return "unstable", f"确认期出口变化：{ip} -> {ip3}", detail
            except (ProbeError, Exception) as exc:
                return "unstable", f"确认期出口失败：{exc}", detail
        return "qualified", "", detail

    def _qualify(self, item, proxy, provider_id, detail):
        account = item["account"]
        ip = detail["ip"]
        ipapi = detail.get("ipapi") or {}
        checks = detail.get("checks") or {"ipapi": ipapi}
        score = detail.get("score", 100 - max_risk_score(checks))
        result_id = self.store.add_result(
            proxy_client_id=proxy["client_id"], account_id=account["id"], ip=ip,
            country=ipapi.get("country_code"), country_code=ipapi.get("country_code"),
            region=ipapi.get("region"), city=ipapi.get("city"),
            isp=ipapi.get("isp"), org=ipapi.get("org"), asn=ipapi.get("asn"),
            latency_ms=detail.get("latency_ms"), score=score, checks=checks,
            provider_client_id=provider_id)
        self.store.update_proxy(proxy["client_id"], status="qualified", ip=ip,
                                country=ipapi.get("country_code"), isp=ipapi.get("isp"))
        result = self.store.get_result(result_id)
        result["proxy"] = {
            "host": proxy["host"], "http_port": proxy["port"],
            "https_port": None, "token": proxy["token"],
            "token_masked": mask_token(proxy["token"]),
        }
        with self._lock:
            self.stats["qualified"] += 1
            self.results.append(result)
            self._latest_qualified = result
        self.store.add_attempt(self.run_id, account["id"], provider_id, "qualified",
                               f"评分 {score}", latency_ms=detail.get("latency_ms"), ip=ip)
        cache = ProviderCache(self.store, skip_used=self.config["skip_used"])
        cache.record(provider_id, self.config.get("country_code", ""), "qualified", f"评分 {score}")
        self._batch_tracker.mark_qualified(provider_id)
        self.log("success", f"合格：{ip}（{ipapi.get('isp')}，延迟 {detail.get('latency_ms', 0):.0f}ms，评分 {score}）")
        self.emit({"type": "result", "result": self._public_result(result)})
        self._notify(self.on_qualified, self._public_result(result))

    def _reject_proxy(self, item, proxy, provider_id, country_code, cache, verdict, reason):
        account = item["account"]
        self._reject(provider_id, country_code, cache, verdict, reason)
        self._batch_tracker.mark_bad(provider_id)
        try:
            item["client"].remove_client(proxy["client_id"])
            self.store.update_proxy(proxy["client_id"], status="deleted")
        except Exception as exc:
            self.log("warn", f"删除不合格代理 {proxy['client_id']} 失败（URnetwork：{exc}）")
            self.store.update_proxy(proxy["client_id"], status="abandoned")
        self.invalidate_slots_cache(item["account"]["id"])

    def _reject(self, provider_id, country_code, cache, verdict, reason):
        with self._lock:
            self.stats["rejected"] += 1
            by_verdict = self.stats.get("by_verdict")
            if by_verdict is not None and verdict in by_verdict:
                by_verdict[verdict] += 1
        self.store.add_attempt(self.run_id, None, provider_id, verdict, reason)
        # 国家不符是查询参数的问题，不是提供商的问题：不写提供商缓存。
        if provider_id and verdict != "country_mismatch":
            cache.record(provider_id, country_code, verdict, reason)
        self.log("info", f"淘汰（{verdict}）：{reason}")

    def _public_result(self, result):
        """去掉 token 明文的结果（给前端/SSE 用）。"""
        out = dict(result)
        proxy = dict(out.get("proxy") or {})
        proxy.pop("token", None)
        proxy.pop("auth_token", None)
        out["proxy"] = proxy
        return out

    # -- 我的代理：复测与重新固定 --
    def retest_proxy(self, client_id):
        proxy = self.store.get_proxy(client_id)
        if proxy is None:
            raise ValueError("找不到该代理")
        account = self.store.get_account(proxy["account_id"])
        from .security import get_secret

        api_key = get_secret(f"account:{account['id']}:api_key")
        proxies = self.client_factory(api_key).get_proxies()["proxies"]
        token = None
        for entry in proxies:
            pc = entry.get("proxy_client") or {}
            if entry.get("client_id") == client_id or pc.get("client_id") == client_id:
                token = pc.get("auth_token") or entry.get("auth_token")
        if not token:
            raise ValueError("该代理没有可用的 token，可能已被停用")
        ip, latency = self.probe_fn(proxy["host"], proxy["http_port"], token,
                                    timeout=config.EXIT_PROBE_TIMEOUT)
        self.store.update_proxy(client_id, ip=ip)
        return {"ip": ip, "latency_ms": latency}

    def repin_proxy(self, client_id, provider_client_id):
        """按提供商 ID 重新固定：删旧代理，自动挑有空槽的账号建新的。"""
        old = self.store.get_proxy(client_id)
        if old is None:
            raise ValueError("找不到该代理")
        clients = self._clients()
        target = None
        for item in clients:
            if self.used_slots(item["account"]["id"]) < self.slots_for(item["plan_pro"]):
                target = item
                break
        if target is None:
            raise RuntimeError("所有账号都没有空槽位")
        from .security import get_secret

        old_account = self.store.get_account(old["account_id"])
        old_key = get_secret(f"account:{old_account['id']}:api_key")
        try:
            self.client_factory(old_key).remove_client(client_id)
        except Exception as exc:
            self.log("warn", f"删除旧代理失败（URnetwork：{exc}）")
        self.store.update_proxy(client_id, status="deleted")
        try:
            created = target["client"].create_proxy(provider_client_id=provider_client_id)
        except URNetworkError as exc:
            raise RuntimeError(f"重新固定失败：{exc.message}") from exc
        new_id = created.get("client_id")
        self.store.add_proxy(target["account"]["id"], new_id, provider_client_id,
                             created.get("proxy_host"), created.get("http_proxy_port"),
                             created.get("https_proxy_port"))
        self.store.update_proxy(new_id, status="qualified")
        self.invalidate_slots_cache()
        return {"client_id": new_id, "account_label": target["account"]["label"]}
