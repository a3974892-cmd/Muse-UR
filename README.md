# UR家宽优选（VPS 版）

在手机上筛选 URnetwork 的家宽 IP：自动建代理、测出口、查运营商和纯净度，不合格就删掉换下一个，直到找到满意的 IP，然后一键导入 Clash / FlClash / 小火箭。

程序跑在你自己的 VPS 上，24 小时在线；手机只是遥控器，锁屏、关掉浏览器都不影响筛选。

> **只在电脑上用？** 直接下载 Windows 版 [UR家宽优选](https://github.com/a3974892-cmd/ur-jiakuan-youxuan/releases)，双击就能用，不需要 VPS。

---

## 准备

| 需要 | 说明 |
|---|---|
| 一台 VPS | 海外机房（香港、日本、新加坡、美国都行），内存 ≥ 512 MB，硬盘剩余 ≥ 300 MB。系统支持 **Debian 11+ / Ubuntu 22.04+ / Alpine 3.19+** |
| 一个 Tailscale 账号 | 免费，打开 https://login.tailscale.com 用 Google / GitHub / Microsoft 账号登录就算注册好了 |
| 一个 URnetwork 账号 | https://ur.io 注册，免费版就能用 |

中国大陆的 VPS 不推荐：连 URnetwork 不稳定，用域名还要备案。

### 有好几台 VPS？先检测选一台

在每台 VPS 上跑一次（只读，不会安装或修改任何东西）：

```sh
sh -c "$(curl -fsSL https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/check.sh)"
```

没有 curl 就把 `curl -fsSL` 换成 `wget -qO-`。最后一行是结论，例如：

```
评分 95/100（很合适）  位置 HK  UR接口 0.67s  代理节点 165ms  硬盘 593MB
```

选评分最高的；评分接近时选离你近的，测出的延迟更有参考价值。安装时也会自动先检测一遍，有硬伤（硬盘不够、连不上 URnetwork 等）会直接停下，系统不会有任何改动。

---

## 安装（一条命令）

SSH 登录 VPS，用 root 执行：

```sh
sh -c "$(curl -fsSL https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/install.sh)"
```

系统里没有 curl（比如 Alpine）就用：

```sh
sh -c "$(wget -qO- https://raw.githubusercontent.com/a3974892-cmd/Muse-UR/main/install.sh)"
```

安装过程中你只需要做三件事：

1. **登录 Tailscale**：屏幕上出现 `https://login.tailscale.com/...` 的链接，用手机或电脑打开，登录确认。
2. **同意开启 HTTPS 和 Funnel**（只有第一次）：如果又出现链接，打开它，在 Tailscale 后台点同意。
3. **设置管理密码**：至少 8 位，输入时屏幕不显示，这是正常的。

装完后屏幕上会显示：

```
手机页面（日常使用，不用开 Tailscale）：https://urfilter.xxxx.ts.net:8443/app/
管理网页（添加账号用，要开 Tailscale）：https://urfilter.xxxx.ts.net
令牌（只显示这一次，请立即复制保存，不要发给任何人）：
    xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

**把手机页面地址和令牌存好。**

> 想给设备换个名字（会出现在网址里，别用真名或手机号）：在命令前加 `TS_HOSTNAME=myvps `，例如 `TS_HOSTNAME=myvps sh -c "$(curl ...)"`。

---

## 使用

1. 手机浏览器打开**手机页面**（`https://...ts.net:8443/app/`），右上角「设置」里填**令牌**，保存。
2. 账号区点「**添加账号**」：到 [ur.io 账号设置页](https://ur.io/app/account/settings) 生成授权码，粘贴进去。
3. 选国家、州、运营商、检测网站和质量条件，点「**开始筛选**」。也可以在底部输入框里说一句话，比如「美国 AT&T，原生，纯净度 25 以内，给我 Clash 格式」。
4. 筛到合格的 IP 后，在结果卡片上「复制格式」，或在「我的代理」里**复制订阅链接**，粘贴到 Clash / FlClash / 小火箭的订阅里导入。

建议把手机页面「添加到主屏幕」，用起来和 App 一样。

**手机不需要装 Tailscale。** 只有想用管理网页（删除账号、改密码）时，才需要手机或电脑装 Tailscale 并登录同一个账号。

---

## 关于多账号

URnetwork 官方表示**可以用工具扫描，但不建议使用太多账号**。所以本工具默认最多 3 个账号，添加第 2 个时会提示。免费账号每个只有 1 个代理槽位、每分钟最多建 5 个代理，工具会自动控速。

请适度使用，别给官方添麻烦，这个工具才能一直用下去。

---

## 更新、管理、卸载

**更新**：再执行一次安装命令。账号、密码、令牌都会保留。

**常用命令**（Debian / Ubuntu；Alpine 把 `systemctl xxx urfilter` 换成 `rc-service urfilter xxx`）：

```sh
systemctl status urfilter          # 看运行状态
systemctl restart urfilter         # 重启
journalctl -u urfilter -n 50       # 看日志（Alpine：tail -n 50 /var/log/urfilter.log）
```

**忘记令牌 / 令牌泄露**：重新生成，旧令牌立即失效：

```sh
su urfilter -s /bin/sh -c 'cd /opt/urfilter && URFILTER_DATA_DIR=/var/lib/urfilter venv/bin/python -m app.main --create-agent-token'
```

**忘记管理密码**：

```sh
su urfilter -s /bin/sh -c 'cd /opt/urfilter && URFILTER_DATA_DIR=/var/lib/urfilter venv/bin/python -m app.main --set-password --force'
```

**配置文件** `/var/lib/urfilter/urfilter.conf`（改完重启服务）：

| 配置 | 说明 |
|---|---|
| `MAX_ACCOUNTS=3` | 账号上限，最大 10 |
| `PUSH_SERVICE=pushplus` + `PUSH_KEY=...` | 筛到 IP 时推送到微信（[PushPlus](https://www.pushplus.plus)；也支持 `serverchan`） |

**卸载**：

```sh
systemctl disable --now urfilter; rm -f /etc/systemd/system/urfilter.service   # Alpine：rc-update del urfilter; rc-service urfilter stop; rm /etc/init.d/urfilter
tailscale funnel --https=8443 off; tailscale serve --https=443 off
rm -rf /opt/urfilter /var/lib/urfilter
```

**备份**：`/var/lib/urfilter/` 里的 `master.key` 和 `urfilter.db`。这两个放在一起就能解密出你的 URnetwork API Key，别上传网盘、别发给别人。

---

## 遇到问题

| 现象 | 处理 |
|---|---|
| 手机页面打不开 | 地址要带 `:8443/app/`。VPS 上执行 `tailscale funnel status`，应该看到 `:8443 (Funnel on)` |
| 管理网页显示「意外终止了连接」 | 正常：管理网页只对 Tailscale 内网开放，访问的设备要装 Tailscale 并登录同一个账号 |
| 管理网页 `DNS_PROBE_FINISHED_NXDOMAIN` | Tailscale App 里打开 Use Tailscale DNS；Chrome「使用安全 DNS」别指定第三方 |
| 提示槽位已满 | 账号的代理槽位被占用了（包括别的工具建的）。在「我的代理」里放弃不用的代理，或在 ur.io 删除 |
| 阿里云等 VPS 执行 `tailscale up` 后 SSH 断开 | 安装脚本已自动加上 `--netfilter-mode=off --accept-dns=false`，不会再发生。如果你手动执行过不带参数的 `tailscale up`，用云厂商控制台的 VNC 登录，执行 `tailscale up --netfilter-mode=off --accept-dns=false` |
| 延迟数字偏大 | 测的是「VPS 到家宽出口」的延迟，不是手机的延迟。VPS 离你越近越有参考价值 |

---

## 安全设计

- 程序只监听 VPS 本机（127.0.0.1），由 Tailscale 对外。
- **公网只开放 8443 端口**，上面只有手机页面、筛选接口和订阅地址，全部要令牌（订阅地址靠一长串随机 ID）。管理网页和 `/api/` 只在 Tailscale 内网可见，而且收到经 Funnel 进来的请求会直接拒绝。
- 手机页面只能用**授权码**添加账号，不能直接填 API Key，也不能删除账号。API Key 在 VPS 上加密保存，永远不会返回给浏览器。
- 令牌只存在你手机浏览器里；手机丢了就在 VPS 上重新生成令牌。

---

## 开发

```sh
pip install -r requirements.txt
python -m pytest -q          # 测试（不联网、不用真实账号）
python -m app.main           # 本地模式：http://127.0.0.1:18789
```

改了界面文字后，用 `python scripts/make-fonts.py <字体目录>` 重新生成字体子集。

## 免责声明

本项目与 URnetwork 官方无关，仅供个人合法用途。使用多个免费账号叠加额度可能违反 URnetwork 的使用条款，风险自负。

## 许可证

代码 MIT；字体 Resource Han Rounded 按 SIL OFL 1.1，见 [LICENSE](LICENSE)。
