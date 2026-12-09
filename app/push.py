"""VPS 自推送：合格结果 / 槽位满提示 / 筛选结束三个事件。

推送服务在配置文件里设置（PUSH_SERVICE + PUSH_KEY），都空 = 不推送。
推送内容只含国家、运营商、评分、IP，绝不含任何 token；推送密钥绝不进日志。
推送失败绝不能中断筛选流程：所有发送都包在 try/except 里，只记日志。
"""
import logging

import httpx

from . import countries

logger = logging.getLogger("urfilter")

PUSHPLUS_URL = "https://www.pushplus.plus/send"
SERVERCHAN_URL = "https://sctapi.ftqq.com/{key}.send"
TIMEOUT = 10.0


def _country_name(result):
    code = (result or {}).get("country_code") or (result or {}).get("country") or ""
    return countries.chinese_name(code) or code or "未知"


def _fmt_elapsed(seconds):
    seconds = max(0, int(seconds or 0))
    if seconds < 60:
        return f"{seconds} 秒"
    minutes, secs = divmod(seconds, 60)
    return f"{minutes} 分 {secs} 秒"


def _fmt_qualified(result):
    return ("筛选到合格家宽 IP：{country} {isp}，评分 {score}，IP {ip}").format(
        country=_country_name(result), isp=(result or {}).get("isp") or "未知",
        score=(result or {}).get("score"), ip=(result or {}).get("ip") or "未知")


def send_push(service, key, title, content, http_post=None):
    """按服务官方格式发一条推送；失败只记日志，永不抛错。

    PushPlus：POST https://www.pushplus.plus/send，JSON {token, title, content}。
    Server酱：POST https://sctapi.ftqq.com/<SendKey>.send，表单 {title, desp}。
    注意：推送密钥本身就是这两个接口的鉴权字段（必须出现在请求里），
    但绝不出现在日志中；推送正文（title/content/desp）里绝不含任何 token。
    """
    if not service or not key:
        return False
    post = http_post or httpx.post
    try:
        if service == "pushplus":
            resp = post(PUSHPLUS_URL,
                        json={"token": key, "title": title,
                              "content": content, "template": "txt"},
                        timeout=TIMEOUT)
        elif service == "serverchan":
            resp = post(SERVERCHAN_URL.format(key=key),
                        data={"title": title, "desp": content}, timeout=TIMEOUT)
        else:
            logger.warning("Agent 推送：不支持的服务 %s", service)
            return False
    except Exception as exc:  # noqa: BLE001 - 推送失败绝不能中断筛选流程
        logger.warning("Agent 推送失败（%s）：%s", service, type(exc).__name__)
        return False
    if 200 <= resp.status_code < 300:
        logger.info("Agent 推送已发送（%s）", service)
        return True
    logger.warning("Agent 推送失败（%s）：HTTP %s", service, resp.status_code)
    return False


class PushNotifier:
    """三个筛选事件的推送器；service/key 都空时全部静默。"""

    def __init__(self, service="", key="", http_post=None):
        self.service = (service or "").strip().lower()
        self.key = key or ""
        self._http_post = http_post

    @property
    def enabled(self):
        return bool(self.service and self.key)

    def _send(self, title, content):
        if not self.enabled:
            return False
        return send_push(self.service, self.key, title, content,
                         http_post=self._http_post)

    def notify_qualified(self, result):
        return self._send("URfilter：筛到合格家宽 IP", _fmt_qualified(result))

    def notify_prompt(self, prompt):
        return self._send(
            "URfilter：槽位满，需要你选一下",
            "筛选遇到槽位满，等待选择：{msg}。请打开空间选「保留」或「放弃」。"
            .format(msg=(prompt or {}).get("message") or ""))

    def notify_run_end(self, stats, elapsed_sec):
        stats = stats or {}
        return self._send(
            "URfilter：筛选结束",
            "筛选结束：合格 {q} 个，淘汰 {r} 个，尝试 {a} 次，用时 {s}。".format(
                q=stats.get("qualified", 0), r=stats.get("rejected", 0),
                a=stats.get("attempts", 0), s=_fmt_elapsed(elapsed_sec)))
