/* URfilter 前端：原生 JS + fetch + EventSource，无任何第三方库。
   后端只监听 127.0.0.1:18789；token 由后端注入 window.URF_TOKEN。*/
"use strict";

const TOKEN = window.URF_TOKEN || "";
const SERVER_MODE = window.URF_SERVER_MODE === true;
const DETECTOR_NAMES = { ipapi: "ipapi", ippure: "IPPure", scamalytics: "Scamalytics", proxycheck: "ProxyCheck", ping0: "Ping0" };
const COPY_FORMATS = [
  ["plain", "地址:端口:用户名:密码"],
  ["userpass", "用户名:密码@地址:端口"],
  ["http_url", "http 链接"],
  ["v2rayn", "v2rayN"],
  ["clash", "Clash 节点"],
  ["clash_party", "Clash Party 覆写"],
  ["singbox", "sing-box"],
  ["surge", "Surge"],
  ["loon", "Loon"],
  ["qx", "QX"],
  ["xray", "Xray"],
  ["curl", "curl"],
];
const EXPORT_FORMATS = [["txt", "txt"], ["yaml", "yaml"], ["v2ray", "v2rayN"]];

const state = {
  accounts: [],
  countries: [],
  ispLists: {},
  detectors: [],
  results: [],
  proxies: [],
  subscription: null,
  config: null,
  status: null,
  running: false,
  paused: false,
  prompt: null,
  logFilter: "all",
  autoScroll: true,
  customIsps: [],
  selectedIsps: new Set(),
};

const $ = (id) => document.getElementById(id);
const els = {
  themeToggle: $("themeToggle"), exitBtn: $("exitBtn"), toast: $("toast"),
  runBadge: $("runBadge"),
  accountList: $("accountList"), accountEmpty: $("accountEmpty"), slotsHint: $("slotsHint"),
  authCode: $("authCode"), apiKey: $("apiKey"), apiKeyName: $("apiKeyName"),
  codeField: $("codeField"), keyField: $("keyField"), addAccountBtn: $("addAccountBtn"),
  countrySelect: $("countrySelect"), countryHint: $("countryHint"), regionInput: $("regionInput"),
  regionSelect: $("regionSelect"), regionHint: $("regionHint"),
  ispList: $("ispList"), ispKeyword: $("ispKeyword"), addIspBtn: $("addIspBtn"), ispAny: $("ispAny"),
  detectorList: $("detectorList"), detectorNote: $("detectorNote"),
  reqResidential: $("reqResidential"), reqNative: $("reqNative"),
  reqClean: $("reqClean"), reqNotProxy: $("reqNotProxy"), qualityNote: $("qualityNote"),
  fraudMax: $("fraudMax"), latencyMax: $("latencyMax"), latencyNote: $("latencyNote"),
  maxAttempts: $("maxAttempts"), confirmWait: $("confirmWait"), confirmHint: $("confirmHint"),
  skipUsed: $("skipUsed"), startBtn: $("startBtn"), stopBtn: $("stopBtn"),
  proxyList: $("proxyList"), proxyEmpty: $("proxyEmpty"),
  subName: $("subName"), subFormat: $("subFormat"), createSubBtn: $("createSubBtn"),
  subList: $("subList"), subEmpty: $("subEmpty"),
  securityStep: $("securityStep"), curPassword: $("curPassword"), newPassword: $("newPassword"),
  changePwBtn: $("changePwBtn"), logoutBtn: $("logoutBtn"),
  serverBanner: $("serverBanner"), memStat: $("memStat"), statMemory: $("statMemory"),
  statAttempts: $("statAttempts"), statQualified: $("statQualified"),
  statRejected: $("statRejected"), statElapsed: $("statElapsed"), statSlots: $("statSlots"),
  promptBar: $("promptBar"), promptTitle: $("promptTitle"), promptMsg: $("promptMsg"),
  promptKeepBtn: $("promptKeepBtn"), promptDropBtn: $("promptDropBtn"), promptStopBtn: $("promptStopBtn"),
  results: $("results"), resultCount: $("resultCount"),
  copySubBtn: $("copySubBtn"), regenSubBtn: $("regenSubBtn"), subNote: $("subNote"),
  logBox: $("logBox"), logFilter: $("logFilter"), clearLogBtn: $("clearLogBtn"),
  collapseLogBtn: $("collapseLogBtn"),
};

/* ---------- 通用 ---------- */
function api(path, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  // 本地模式用注入的随机密钥；服务器模式走登录 Cookie（不发 token 头）。
  if (!SERVER_MODE && TOKEN) headers["X-URF-Token"] = TOKEN;
  return fetch(path, Object.assign({ credentials: "same-origin" }, options, { headers })).then(async (res) => {
    if (!res.ok) {
      if (res.status === 401 && SERVER_MODE) { location.href = "/"; throw new Error("登录已过期"); }
      let msg = "请求失败（" + res.status + "）";
      try { const body = await res.json(); if (body && body.detail) msg = body.detail; else if (body && body.error) msg = body.error; } catch (e) { /* 忽略解析错误 */ }
      throw new Error(msg);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  });
}

let toastTimer = null;
function toast(msg, ms = 3000) {
  els.toast.textContent = msg;
  els.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.toast.hidden = true; }, ms);
}

async function copyText(text, okMsg) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  toast(okMsg || "已复制到剪贴板");
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtElapsed(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const m = String(Math.floor(sec / 60)).padStart(2, "0");
  const s = String(sec % 60).padStart(2, "0");
  return m + ":" + s;
}

function scoreColor(score) {
  if (score >= 80) return "#16a34a";
  if (score >= 60) return "#d97706";
  return "#dc2626";
}

/* ---------- 主题 ---------- */
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  els.themeToggle.textContent = theme === "dark" ? "浅色" : "深色";
  try { localStorage.setItem("urf-theme", theme); } catch (e) { /* 忽略 */ }
}
els.themeToggle.addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  applyTheme(cur === "dark" ? "light" : "dark");
});
try {
  const saved = localStorage.getItem("urf-theme");
  if (saved === "dark" || saved === "light") applyTheme(saved);
} catch (e) { /* 忽略 */ }

/* ---------- 退出 ---------- */
els.exitBtn.addEventListener("click", async () => {
  toast("正在清理未确认代理后退出…", 5000);
  try { await api("/api/exit", { method: "POST" }); } catch (e) { /* 后端退出时连接会断开，属正常 */ }
  setTimeout(() => { toast("后端已退出，可以关闭本页。", 5000); }, 1200);
});

/* ---------- 日志（SSE） ---------- */
/* 后端传来的 time 是 Unix 时间戳，统一格式化成 HH:MM:SS 显示；后端保持时间戳不变。 */
function fmtLogTime(time) {
  if (typeof time === "number" && isFinite(time)) {
    return new Date(time * 1000).toLocaleTimeString("zh-CN", { hour12: false });
  }
  if (typeof time === "string" && time) return time;
  return new Date().toLocaleTimeString("zh-CN", { hour12: false });
}
function appendLog(level, msg, time) {
  const line = document.createElement("div");
  line.className = "log-line " + level;
  line.dataset.level = level;
  const t = document.createElement("span");
  t.className = "lt";
  t.textContent = fmtLogTime(time);
  line.appendChild(t);
  line.appendChild(document.createTextNode(msg));
  if (state.logFilter !== "all" && state.logFilter !== level) line.classList.add("hidden-by-filter");
  els.logBox.appendChild(line);
  while (els.logBox.children.length > 500) els.logBox.removeChild(els.logBox.firstChild);
  if (state.autoScroll) els.logBox.scrollTop = els.logBox.scrollHeight;
}
els.logBox.addEventListener("scroll", () => {
  const box = els.logBox;
  state.autoScroll = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
});
els.logFilter.addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-level]");
  if (!btn) return;
  state.logFilter = btn.dataset.level;
  els.logFilter.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b === btn));
  els.logBox.querySelectorAll(".log-line").forEach((line) => {
    line.classList.toggle("hidden-by-filter", state.logFilter !== "all" && line.dataset.level !== state.logFilter);
  });
});
/* 清空日志：只清页面不够——后端内存里还留着历史，SSE 重连/刷新页面会
 * 把旧日志重放回来。所以先调后端清空接口，成功后再清页面。 */
els.clearLogBtn.addEventListener("click", async () => {
  try {
    await api("/api/logs/clear", { method: "POST" });
    els.logBox.innerHTML = "";
  } catch (e) {
    toast("清空失败：后端日志未清除，刷新后旧日志可能重新出现。");
  }
});

function connectLogs() {
  // 服务器模式走登录 Cookie（EventSource 不支持自定义头），本地模式用 token 参数。
  const url = SERVER_MODE ? "/api/logs/stream" : "/api/logs/stream?token=" + encodeURIComponent(TOKEN);
  const src = new EventSource(url);
  src.onmessage = (ev) => {
    let data;
    try { data = JSON.parse(ev.data); } catch (e) { return; }
    if (data.type === "log") appendLog(data.level || "info", data.msg, data.time);
    else if (data.type === "state") applyStatus(data);
    else if (data.type === "prompt") showPrompt(data.kind, data.message);
    else if (data.type === "result" && data.result) upsertResult(data.result);
  };
  src.onerror = () => { /* EventSource 会自动重连 */ };
}

/* ---------- 状态 ---------- */
/* 已用时间：运行中每秒更新（基于开始时间算，/api/status 轮询每 5 秒校准一次）。 */
let elapsedBaseMs = null;
function tickElapsed() {
  if (state.running && elapsedBaseMs != null) {
    els.statElapsed.textContent = fmtElapsed((Date.now() - elapsedBaseMs) / 1000);
  }
}
setInterval(tickElapsed, 1000);
function applyStatus(s) {
  if (!s) return;
  const wasRunning = state.running;
  state.status = s;
  state.running = !!s.running;
  state.paused = !!s.paused;
  const stats = s.stats || {};
  els.statAttempts.textContent = stats.attempts || 0;
  els.statQualified.textContent = stats.qualified || 0;
  els.statRejected.textContent = stats.rejected || 0;
  // 注意：elapsed_sec 在 /api/status 返回的顶层，不在 stats 里。
  els.statElapsed.textContent = fmtElapsed(s.elapsed_sec);
  if (s.running && !wasRunning) {
    elapsedBaseMs = Date.now() - (s.elapsed_sec || 0) * 1000;
  }
  const slots = s.slots || {};
  els.statSlots.textContent = (slots.used || 0) + " / " + (slots.total || 0);
  if (s.memory_mb != null) els.statMemory.textContent = s.memory_mb + " MB";
  els.slotsHint.textContent = "槽位：" + (slots.used || 0) + " / " + (slots.total || 0) + "（已用 / 总数）";
  els.runBadge.textContent = s.paused ? "已暂停" : (s.running ? "运行中" : "未运行");
  els.runBadge.className = "badge " + (s.paused ? "paused" : (s.running ? "running" : "idle"));
  els.startBtn.disabled = s.running;
  els.stopBtn.disabled = !s.running;
  if (s.prompt) showPrompt(s.prompt.kind, s.prompt.message);
  else if (!state.prompt) hidePrompt();
  if (Array.isArray(s.accounts)) renderAccounts(s.accounts);
}

async function refreshStatus() {
  try { applyStatus(await api("/api/status")); } catch (e) { /* 后端未就绪时静默 */ }
}

/* ---------- 账号 ---------- */
function accountLabel(a, idx) {
  return "账号" + (idx + 1);
}
function renderAccounts(list) {
  state.accounts = list;
  els.accountList.innerHTML = "";
  els.accountEmpty.hidden = list.length > 0;
  list.forEach((a, i) => {
    const li = document.createElement("li");
    li.className = "account-item";
    const top = document.createElement("div");
    top.className = "account-top";
    const name = document.createElement("strong");
    name.textContent = accountLabel(a, i);
    const plan = document.createElement("span");
    plan.className = "plan" + (a.plan_pro ? " pro" : "");
    plan.textContent = a.plan_pro ? "Pro" : "免费";
    const spacer = document.createElement("span");
    spacer.className = "spacer";
    const sw = document.createElement("label");
    sw.className = "switch";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = !!a.enabled;
    cb.addEventListener("change", () => toggleAccount(a.id, cb.checked));
    sw.appendChild(cb);
    sw.appendChild(document.createTextNode("参与筛选"));
    const del = document.createElement("button");
    del.className = "icon-btn";
    del.type = "button";
    del.textContent = "移除";
    del.addEventListener("click", () => removeAccount(a.id));
    top.append(name, plan, spacer, sw, del);
    const meta = document.createElement("div");
    meta.className = "account-meta";
    const masked = a.masked_email || "";
    const proxies = a.proxies != null ? a.proxies : (a.proxy_count != null ? a.proxy_count : 0);
    meta.textContent = (a.label && a.label !== masked ? a.label + " · " : "") + masked + " · 代理 " + proxies + " 个";
    li.append(top, meta);
    els.accountList.appendChild(li);
  });
}
async function loadAccounts() {
  try { renderAccounts(await api("/api/accounts")); } catch (e) { appendLog("error", "加载账号失败：" + e.message); }
}
async function toggleAccount(id, enabled) {
  try { await api("/api/accounts/" + encodeURIComponent(id), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) }); }
  catch (e) { toast("切换失败：" + e.message); loadAccounts(); }
}
async function removeAccount(id) {
  if (!confirm("确定移除该账号吗？该账号的代理将被一并清理。")) return;
  try { await api("/api/accounts/" + encodeURIComponent(id), { method: "DELETE" }); toast("已移除账号"); loadAccounts(); refreshStatus(); }
  catch (e) { toast("移除失败：" + e.message); }
}
document.querySelectorAll('input[name="accountMode"]').forEach((r) => {
  r.addEventListener("change", () => {
    const mode = document.querySelector('input[name="accountMode"]:checked').value;
    els.codeField.hidden = mode !== "code";
    els.keyField.hidden = mode !== "key";
  });
});
els.addAccountBtn.addEventListener("click", async () => {
  const mode = document.querySelector('input[name="accountMode"]:checked').value;
  let body;
  if (mode === "code") {
    const code = els.authCode.value.trim();
    if (!code) { toast("请先填写授权码"); return; }
    body = { mode: "code", auth_code: code };
  } else {
    const key = els.apiKey.value.trim();
    if (!key) { toast("请先填写 API Key"); return; }
    body = { mode: "key", api_key: key };
    const name = els.apiKeyName.value.trim();
    if (name) body.name = name;
  }
  els.addAccountBtn.disabled = true;
  try {
    const res = await api("/api/accounts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    toast("账号添加成功");
    if (res && res.notice) appendLog("warn", res.notice);
    els.authCode.value = ""; els.apiKey.value = ""; els.apiKeyName.value = "";
    loadAccounts(); refreshStatus();
  } catch (e) { toast("添加失败：" + e.message); }
  els.addAccountBtn.disabled = false;
});

/* ---------- 国家与运营商 ---------- */
async function loadCountries() {
  try {
    const list = await api("/api/countries");
    state.countries = list;
    els.countrySelect.innerHTML = "";
    if (!list.length) {
      els.countrySelect.innerHTML = "<option value=\"\">暂无可用国家</option>";
      return;
    }
    list.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.location_id;
      opt.textContent = (c.name_zh || c.name) + "（" + c.country_code + "）· " + (c.provider_count || 0) + " 个提供商";
      els.countrySelect.appendChild(opt);
    });
    onCountryChange();
  } catch (e) { appendLog("error", "加载国家列表失败：" + e.message); }
}
els.countrySelect.addEventListener("change", onCountryChange);
function onCountryChange() {
  const id = els.countrySelect.value;
  const c = state.countries.find((x) => String(x.location_id) === String(id));
  els.countryHint.textContent = c ? "提供商数量：" + (c.provider_count || 0) : "";
  state.selectedIsps.clear();
  state.customIsps = [];
  renderIsps();
  loadIspLists();
  loadRegions();
}
/* 州/省下拉：枚举该国提供商按地区汇总（后端缓存 10 分钟）。枚举失败时
 * 回退为可输入的文本框，不要卡住流程。 */
async function loadRegions() {
  const id = els.countrySelect.value;
  els.regionSelect.innerHTML = "<option value=\"\">不限</option>";
  els.regionSelect.hidden = true;
  els.regionInput.hidden = true;
  els.regionInput.value = "";
  els.regionHint.textContent = "";
  if (!id) return;
  try {
    const data = await api("/api/regions?location_id=" + encodeURIComponent(id)
      + "&country_code=" + encodeURIComponent(currentCountryCode()));
    const regions = (data && data.regions) || [];
    if (!regions.length) throw new Error((data && data.error) || "无地区数据");
    regions.forEach((r) => {
      const opt = document.createElement("option");
      opt.value = r.name;
      opt.textContent = r.label + " · " + r.count + " 个";
      els.regionSelect.appendChild(opt);
    });
    els.regionSelect.hidden = false;
  } catch (e) {
    els.regionInput.hidden = false;
    els.regionHint.textContent = "地区列表加载失败，可手动输入。";
  }
}
function selectedRegion() {
  if (!els.regionSelect.hidden) return els.regionSelect.value;
  return els.regionInput.value.trim();
}
async function loadIspLists() {
  try {
    state.ispLists = await api("/api/isp-lists");
    renderIsps();
  } catch (e) { appendLog("error", "加载运营商列表失败：" + e.message); }
}
function currentCountryCode() {
  const id = els.countrySelect.value;
  const c = state.countries.find((x) => String(x.location_id) === String(id));
  return c ? c.country_code : "";
}
function renderIsps() {
  const code = currentCountryCode();
  const list = (state.ispLists && state.ispLists[code]) || [];
  els.ispList.innerHTML = "";
  if (!list.length && !state.customIsps.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = code ? "该国家暂无收录，可填写自定义关键词。" : "请先选择国家。";
    els.ispList.appendChild(p);
    return;
  }
  const all = list.concat(state.customIsps.map((name) => ({ name, recommended: false, custom: true })));
  all.forEach((isp) => {
    const label = document.createElement("label");
    label.className = "check-row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = state.selectedIsps.has(isp.name);
    cb.disabled = els.ispAny.checked;
    cb.addEventListener("change", () => {
      if (cb.checked) state.selectedIsps.add(isp.name); else state.selectedIsps.delete(isp.name);
      els.ispAny.checked = state.selectedIsps.size === 0;
    });
    label.appendChild(cb);
    label.appendChild(document.createTextNode(isp.name));
    if (isp.recommended) {
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = "推荐";
      label.appendChild(tag);
    }
    if (isp.regions && isp.regions.length) {
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = isp.regions.join("、");
      label.appendChild(sub);
    }
    els.ispList.appendChild(label);
  });
}
els.ispAny.addEventListener("change", () => {
  if (els.ispAny.checked) state.selectedIsps.clear();
  renderIsps();
});
function addCustomIsp() {
  const kw = els.ispKeyword.value.trim();
  if (!kw) { toast("请先输入关键词"); return; }
  if (!state.customIsps.includes(kw)) state.customIsps.push(kw);
  state.selectedIsps.add(kw);
  els.ispAny.checked = false;
  els.ispKeyword.value = "";
  renderIsps();
}
els.addIspBtn.addEventListener("click", addCustomIsp);
els.ispKeyword.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); addCustomIsp(); } });

/* ---------- 检测与质量 ---------- */
async function loadDetectors() {
  try {
    state.detectors = await api("/api/detectors");
    renderDetectors();
  } catch (e) { appendLog("error", "加载检测网站失败：" + e.message); }
}
function renderDetectors() {
  els.detectorList.innerHTML = "";
  state.detectors.forEach((d) => {
    const label = document.createElement("label");
    label.className = "check-row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = d.id;
    cb.checked = d.id === "ipapi" || !!d.checked;
    cb.disabled = d.id === "ipapi";
    cb.addEventListener("change", updateQualityAvailability);
    label.appendChild(cb);
    label.appendChild(document.createTextNode(DETECTOR_NAMES[d.id] || d.name));
    if (d.note) {
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = d.note;
      label.appendChild(sub);
    }
    els.detectorList.appendChild(label);
  });
  els.detectorNote.textContent = "ipapi 为必选检测项，不可取消。";
  updateQualityAvailability();
}
function selectedDetectorIds() {
  const ids = [];
  els.detectorList.querySelectorAll('input[type="checkbox"]:checked').forEach((cb) => ids.push(cb.value));
  if (!ids.includes("ipapi")) ids.unshift("ipapi");
  return ids;
}
/* 质量条件与所选检测网站的支持能力联动（逻辑在 quality.js，可单测）：
 * 只要有任何一个选中的网站支持该项就可用，全部都不支持才置灰；
 * 提示文字说“需要什么”，例如“原生 IP：需要勾选 IPPure、Ping0”。 */
function updateQualityAvailability() {
  const selected = state.detectors.filter((d) => selectedDetectorIds().includes(d.id));
  const result = computeQualityAvailability(selected, state.detectors,
    (id) => DETECTOR_NAMES[id] || id);
  Object.keys(result.disabled).forEach((key) => {
    const box = els[key];
    const row = box.closest(".check-row");
    if (result.disabled[key]) {
      box.checked = false;
      box.disabled = true;
      row.classList.add("disabled");
    } else {
      box.disabled = false;
      row.classList.remove("disabled");
    }
  });
  if (result.fraudDisabled) els.fraudMax.value = "";
  els.fraudMax.disabled = result.fraudDisabled;
  els.qualityNote.hidden = result.reasons.length === 0;
  els.qualityNote.textContent = result.reasons.length ? result.reasons.join("；") + "。" : "";
}

/* ---------- 运行方式 ---------- */
function runMode() {
  return document.querySelector('input[name="runMode"]:checked').value;
}
function syncConfirmHint() {
  const mode = runMode();
  if (mode === "random") {
    els.confirmHint.textContent = "随机分配：确认等待至少 300 秒，低于 300 将自动按 300 执行。";
    if (Number(els.confirmWait.value) < 300) els.confirmWait.value = 300;
  } else {
    els.confirmHint.textContent = "固定运营商：默认等待 20 秒。";
  }
}
document.querySelectorAll('input[name="runMode"]').forEach((r) => r.addEventListener("change", syncConfirmHint));
els.confirmWait.addEventListener("change", syncConfirmHint);

els.startBtn.addEventListener("click", async () => {
  if (!els.countrySelect.value) { toast("请先选择国家"); return; }
  const mode = runMode();
  let wait = Number(els.confirmWait.value) || 0;
  if (mode === "random" && wait < 300) wait = 300;
  const body = {
    country_location_id: els.countrySelect.value,
    region: selectedRegion() || undefined,
    isps: els.ispAny.checked ? [] : Array.from(state.selectedIsps),
    detectors: selectedDetectorIds(),
    require_residential: els.reqResidential.checked && !els.reqResidential.disabled,
    require_native: els.reqNative.checked && !els.reqNative.disabled,
    require_clean_blacklist: els.reqClean.checked && !els.reqClean.disabled,
    require_not_proxy: els.reqNotProxy.checked && !els.reqNotProxy.disabled,
    fraud_max: els.fraudMax.disabled || els.fraudMax.value === "" ? null : Number(els.fraudMax.value),
    latency_max_ms: els.latencyMax.value === "" ? null : Number(els.latencyMax.value),
    mode,
    max_attempts: Number(els.maxAttempts.value) || 20,
    confirm_wait_sec: wait,
    skip_used: els.skipUsed.checked,
  };
  els.startBtn.disabled = true;
  try {
    await api("/api/run/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    toast("已开始筛选");
    refreshStatus();
  } catch (e) { toast("启动失败：" + e.message); els.startBtn.disabled = false; }
});
els.stopBtn.addEventListener("click", async () => {
  try { await api("/api/run/stop", { method: "POST" }); toast("已停止，保留已有结果"); refreshStatus(); }
  catch (e) { toast("停止失败：" + e.message); }
});

/* ---------- 槽满提示 ---------- */
function showPrompt(kind, message) {
  state.prompt = { kind, message };
  els.promptBar.hidden = false;
  els.promptMsg.textContent = message || "";
  if (kind === "multi") {
    els.promptTitle.textContent = "槽位已满（多槽位）";
    els.promptKeepBtn.textContent = "全部保留，停止";
    els.promptDropBtn.textContent = "放弃最新这个，继续跑";
  } else {
    els.promptTitle.textContent = "槽位已满（单槽位）";
    els.promptKeepBtn.textContent = "使用，停止";
    els.promptDropBtn.textContent = "放弃，继续跑";
  }
}
function hidePrompt() {
  state.prompt = null;
  els.promptBar.hidden = true;
}
async function answerRun(decision) {
  try {
    await api("/api/run/answer", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision }) });
    hidePrompt();
    refreshStatus();
  } catch (e) { toast("提交失败：" + e.message); }
}
els.promptKeepBtn.addEventListener("click", () => answerRun("keep"));
els.promptDropBtn.addEventListener("click", () => answerRun("drop"));
els.promptStopBtn.addEventListener("click", async () => {
  try { await api("/api/run/stop", { method: "POST" }); hidePrompt(); toast("已停止并保留结果"); refreshStatus(); }
  catch (e) { toast("停止失败：" + e.message); }
});

/* ---------- 结果 ---------- */
function checkStatus(check) {
  if (!check || typeof check !== "object") return "unknown";
  if (check.status) return check.status;
  if (typeof check.pass === "boolean") return check.pass ? "pass" : "fail";
  if (typeof check.ok === "boolean") return check.ok ? "pass" : "fail";
  if (typeof check.result === "string") return check.result;
  return "unknown";
}
function checkDetail(check) {
  if (!check || typeof check !== "object") return "";
  const parts = [];
  if (check.fraud_score != null) parts.push("欺诈分 " + check.fraud_score);
  if (check.residential != null) parts.push(check.residential ? "家宽" : "非家宽");
  if (check.native != null) parts.push(check.native ? "原生" : "非原生");
  if (check.blacklisted != null) parts.push(check.blacklisted ? "在黑名单" : "黑名单干净");
  if (check.is_proxy != null) parts.push(check.is_proxy ? "识别为代理" : "非代理");
  if (check.detail) parts.push(check.detail);
  if (check.note) parts.push(check.note);
  return parts.join(" · ");
}
function renderResults() {
  els.results.innerHTML = "";
  els.resultCount.textContent = state.results.length;
  if (!state.results.length) {
    const p = document.createElement("p");
    p.className = "empty-line";
    p.textContent = "暂无合格结果，开始筛选后符合条件的 IP 会出现在这里。";
    els.results.appendChild(p);
    return;
  }
  state.results.forEach((r) => {
    const card = document.createElement("article");
    card.className = "result-card";
    const head = document.createElement("div");
    head.className = "result-head";
    const ip = document.createElement("span");
    ip.className = "result-ip";
    ip.textContent = r.ip || "";
    const country = document.createElement("span");
    country.className = "result-country";
    country.textContent = r.country || r.country_code || "";
    const meta = document.createElement("span");
    meta.className = "result-meta";
    meta.textContent = [r.region, r.city, r.isp, r.org, r.asn ? "ASN " + r.asn : ""].filter(Boolean).join(" · ");
    const lat = document.createElement("span");
    lat.className = "result-latency";
    lat.textContent = r.latency_ms != null ? "延迟 " + r.latency_ms + " ms" : "";
    head.append(ip, country, meta, lat);

    const scoreRow = document.createElement("div");
    scoreRow.className = "score-row";
    const scoreLabel = document.createElement("span");
    scoreLabel.className = "score-label";
    scoreLabel.textContent = "评分";
    const track = document.createElement("div");
    track.className = "score-track";
    const fill = document.createElement("div");
    fill.className = "score-fill";
    const score = Number(r.score) || 0;
    fill.style.width = Math.max(0, Math.min(100, score)) + "%";
    fill.style.background = scoreColor(score);
    track.appendChild(fill);
    const num = document.createElement("span");
    num.className = "score-num";
    num.textContent = score + " / 100";
    scoreRow.append(scoreLabel, track, num);

    const checks = document.createElement("div");
    checks.className = "checks";
    const checkMap = r.checks || {};
    Object.keys(DETECTOR_NAMES).forEach((id) => {
      if (!(id in checkMap)) return;
      const st = checkStatus(checkMap[id]);
      const chip = document.createElement("span");
      chip.className = "check-chip " + (st === "pass" ? "pass" : st === "fail" ? "fail" : "");
      const detail = checkDetail(checkMap[id]);
      chip.textContent = (DETECTOR_NAMES[id] || id) + "：" + (st === "pass" ? "通过" : st === "fail" ? "失败" : "未知") + (detail ? "（" + detail + "）" : "");
      checks.appendChild(chip);
    });
    const provider = document.createElement("div");
    provider.className = "result-meta";
    provider.style.marginTop = "8px";
    provider.textContent = "提供商 ID：" + (r.provider_client_id || "—") + (r.account_label ? " · 账号：" + r.account_label : "") + (r.proxy && r.proxy.token_masked ? " · Token：" + r.proxy.token_masked : "");
    if (r.created_at) provider.textContent += " · " + r.created_at;

    const foot = document.createElement("div");
    foot.className = "result-foot";
    const copyGroup = document.createElement("div");
    copyGroup.className = "copy-group";
    COPY_FORMATS.forEach(([format, label]) => {
      const b = document.createElement("button");
      b.className = "btn";
      b.type = "button";
      b.textContent = label;
      b.addEventListener("click", () => copyResult(r.id, format, label));
      copyGroup.appendChild(b);
    });
    const exportGroup = document.createElement("div");
    exportGroup.className = "export-group";
    EXPORT_FORMATS.forEach(([format, label]) => {
      const b = document.createElement("button");
      b.className = "btn sm";
      b.type = "button";
      b.textContent = "导出 " + label;
      b.addEventListener("click", () => exportResult(r.id, format));
      exportGroup.appendChild(b);
    });
    foot.append(copyGroup, exportGroup);
    card.append(head, scoreRow, checks, provider, foot);
    els.results.appendChild(card);
  });
}
function upsertResult(result) {
  const idx = state.results.findIndex((r) => r.id === result.id);
  if (idx >= 0) state.results[idx] = result; else state.results.unshift(result);
  renderResults();
}
async function loadResults() {
  try { state.results = await api("/api/results"); renderResults(); } catch (e) { appendLog("error", "加载结果失败：" + e.message); }
}
async function copyResult(id, format, label) {
  try {
    const data = await api("/api/results/" + encodeURIComponent(id) + "/copy?format=" + encodeURIComponent(format));
    await copyText(typeof data === "string" ? data : data.text, "已复制：" + label);
  } catch (e) { toast("复制失败：" + e.message); }
}
async function exportResult(id, format) {
  try {
    const headers = {};
    if (!SERVER_MODE && TOKEN) headers["X-URF-Token"] = TOKEN;
    const res = await fetch("/api/results/" + encodeURIComponent(id) + "/export?format=" + encodeURIComponent(format), { headers });
    if (!res.ok) throw new Error("导出失败（" + res.status + "）");
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "urfilter-" + id + "." + (format === "yaml" ? "yaml" : "txt");
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    toast("导出文件含代理 token，不要外传。");
  } catch (e) { toast("导出失败：" + e.message); }
}

/* ---------- 订阅 ---------- */
async function loadSubscription() {
  try {
    state.subscription = await api("/api/subscription");
  } catch (e) { /* 订阅未生成时静默 */ }
  loadSubscriptions();
}
async function loadSubscriptions() {
  try {
    const list = await api("/api/subscriptions");
    els.subList.innerHTML = "";
    els.subEmpty.hidden = list.length > 0;
    list.forEach((s) => {
      const li = document.createElement("li");
      li.className = "account-item";
      const top = document.createElement("div");
      top.className = "account-top";
      const name = document.createElement("strong");
      name.textContent = s.name || "订阅";
      const fmt = document.createElement("span");
      fmt.className = "plan" + (s.format === "base64" ? " pro" : "");
      fmt.textContent = s.format === "base64" ? "Base64 URI 列表" : "Clash YAML";
      const spacer = document.createElement("span");
      spacer.className = "spacer";
      const copy = document.createElement("button");
      copy.className = "btn sm";
      copy.type = "button";
      copy.textContent = "复制链接";
      copy.disabled = !!s.revoked;
      copy.addEventListener("click", () => copyText(s.url, "订阅链接已复制"));
      const revoke = document.createElement("button");
      revoke.className = "icon-btn";
      revoke.type = "button";
      revoke.textContent = s.revoked ? "已作废" : "作废";
      revoke.disabled = !!s.revoked;
      revoke.addEventListener("click", () => revokeSubscription(s.id));
      top.append(name, fmt, spacer, copy, revoke);
      const meta = document.createElement("div");
      meta.className = "account-meta";
      meta.textContent = s.url + (s.revoked ? " · 已作废" : "");
      li.append(top, meta);
      els.subList.appendChild(li);
    });
  } catch (e) { appendLog("error", "加载订阅列表失败：" + e.message); }
}
async function revokeSubscription(id) {
  if (!confirm("确定作废该订阅吗？作废后该地址立即失效，客户端无法再更新。")) return;
  try {
    await api("/api/subscriptions/" + encodeURIComponent(id) + "/revoke", { method: "POST" });
    toast("订阅已作废");
    loadSubscriptions();
  } catch (e) { toast("作废失败：" + e.message); }
}
els.createSubBtn.addEventListener("click", async () => {
  const body = { name: els.subName.value.trim(), format: els.subFormat.value };
  try {
    await api("/api/subscriptions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    toast("订阅已创建");
    els.subName.value = "";
    loadSubscriptions();
  } catch (e) { toast("创建失败：" + e.message); }
});
els.copySubBtn.addEventListener("click", async () => {
  if (!state.subscription) await loadSubscription();
  if (state.subscription && state.subscription.url) await copyText(state.subscription.url, "订阅链接已复制");
  else toast("暂无订阅链接");
});
els.regenSubBtn.addEventListener("click", async () => {
  try {
    state.subscription = await api("/api/subscription/regenerate", { method: "POST" });
    toast("订阅链接已重新生成");
    loadSubscriptions();
  } catch (e) { toast("重新生成失败：" + e.message); }
});

/* ---------- 我的代理 ---------- */
function renderProxies() {
  els.proxyList.innerHTML = "";
  els.proxyEmpty.hidden = state.proxies.length > 0;
  state.proxies.forEach((p) => {
    const li = document.createElement("li");
    li.className = "proxy-item";
    const top = document.createElement("div");
    top.className = "proxy-top";
    const host = document.createElement("strong");
    host.textContent = p.ip || p.host || "";
    const spacer = document.createElement("span");
    spacer.className = "spacer";
    const status = document.createElement("span");
    status.className = "plan" + (p.status === "active" ? " pro" : "");
    status.textContent = p.status || "";
    top.append(host, spacer, status);
    const meta = document.createElement("div");
    meta.className = "proxy-meta";
    meta.textContent = [p.country, p.isp, p.account_label, p.provider_client_id ? "提供商 ID：" + p.provider_client_id : "", p.created_at].filter(Boolean).join(" · ");
    const actions = document.createElement("div");
    actions.className = "proxy-actions";
    const retest = document.createElement("button");
    retest.className = "btn sm";
    retest.type = "button";
    retest.textContent = "检测当前出口";
    retest.addEventListener("click", () => retestProxy(p.client_id, retest));
    const del = document.createElement("button");
    del.className = "btn sm";
    del.type = "button";
    del.textContent = "删除";
    del.addEventListener("click", () => deleteProxy(p.client_id));
    const repinInput = document.createElement("input");
    repinInput.type = "text";
    repinInput.placeholder = "新的提供商 ID";
    repinInput.setAttribute("aria-label", "新的提供商 ID");
    const repin = document.createElement("button");
    repin.className = "btn sm";
    repin.type = "button";
    repin.textContent = "重新固定";
    repin.addEventListener("click", () => repinProxy(p.client_id, repinInput.value.trim()));
    actions.append(retest, del, repinInput, repin);
    li.append(top, meta, actions);
    els.proxyList.appendChild(li);
  });
}
async function loadProxies() {
  try { state.proxies = await api("/api/proxies"); renderProxies(); } catch (e) { appendLog("error", "加载代理列表失败：" + e.message); }
}
async function retestProxy(clientId, btn) {
  btn.disabled = true;
  btn.textContent = "检测中…";
  try {
    const data = await api("/api/proxies/" + encodeURIComponent(clientId) + "/retest", { method: "POST" });
    toast("当前出口 IP：" + (data.ip || "未知") + "，延迟 " + (data.latency_ms != null ? data.latency_ms + " ms" : "未知"));
    loadProxies();
  } catch (e) { toast("检测失败：" + e.message); }
  btn.disabled = false;
  btn.textContent = "检测当前出口";
}
async function deleteProxy(clientId) {
  if (!confirm("确定删除该代理吗？")) return;
  try { await api("/api/proxies/" + encodeURIComponent(clientId), { method: "DELETE" }); toast("已删除代理"); loadProxies(); refreshStatus(); }
  catch (e) { toast("删除失败：" + e.message); }
}
async function repinProxy(clientId, providerClientId) {
  if (!providerClientId) { toast("请先输入新的提供商 ID"); return; }
  try {
    await api("/api/proxies/" + encodeURIComponent(clientId) + "/repin", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider_client_id: providerClientId }) });
    toast("已重新固定到 " + providerClientId + "（自动选择有空槽的账号）");
    loadProxies();
  } catch (e) { toast("重新固定失败：" + e.message); }
}

/* ---------- 配置提示 ---------- */
async function loadConfig() {
  try {
    state.config = await api("/api/config");
    if (state.config.latency_note) els.latencyNote.textContent = state.config.latency_note;
    if (state.config.server_mode) {
      els.serverBanner.hidden = false;
      els.securityStep.hidden = false;
      els.exitBtn.hidden = true;
      els.memStat.hidden = false;
    }
  } catch (e) { /* 使用页面默认文案 */ }
  if (!els.latencyNote.textContent) els.latencyNote.textContent = "延迟是从本机经代理完整访问一次 HTTPS 的耗时，不是 ping；部署在服务器上时测出的是服务器到出口的延迟。";
}

/* ---------- 安全（服务器模式） ---------- */
els.changePwBtn.addEventListener("click", async () => {
  const current = els.curPassword.value;
  const next = els.newPassword.value;
  if (!current || !next) { toast("请填写当前密码和新密码"); return; }
  if (next.length < 8) { toast("新密码至少 8 位"); return; }
  try {
    await api("/api/change-password", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ current_password: current, new_password: next }) });
    toast("密码已修改");
    els.curPassword.value = ""; els.newPassword.value = "";
  } catch (e) { toast("修改失败：" + e.message); }
});
els.logoutBtn.addEventListener("click", async () => {
  try { await api("/api/logout", { method: "POST" }); } catch (e) { /* 忽略 */ }
  location.href = "/";
});

/* ---------- 日志折叠（手机默认折叠） ---------- */
let logCollapsed = false;
function setLogCollapsed(collapsed) {
  logCollapsed = collapsed;
  els.logBox.style.display = collapsed ? "none" : "";
  els.collapseLogBtn.textContent = collapsed ? "展开" : "折叠";
}
els.collapseLogBtn.addEventListener("click", () => setLogCollapsed(!logCollapsed));
if (window.innerWidth < 720) setLogCollapsed(true);

/* ---------- 启动 ---------- */
syncConfirmHint();
loadConfig();
loadAccounts();
loadCountries();
loadDetectors();
loadResults();
loadProxies();
loadSubscription();
refreshStatus();
connectLogs();
setInterval(refreshStatus, 5000);
appendLog("info", "URfilter 已就绪：请添加账号并设置筛选条件。");
