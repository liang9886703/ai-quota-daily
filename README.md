# QuotaCheck · AI 订阅额度

一次查看五项订阅额度，按**周额度最早重置的时间**排序。开始一项长任务前，先看哪组额度快要重置，再看它的 5 小时额度是否够用。Mac 读取已有账号的用量信息，查询过程不向模型发送提示词。

[采集源码](collector/quota.py) · [JSON 入口](collector/quota_snapshot.py) · [HTML 模板](web/quota-widget.html) · [渲染脚本](web/render_quota.py) · [手机端部署](DEPLOY.md) · [Agent 操作指南](SKILL.md)

### iPhone 桌面小组件

<p>
  <img src="docs/images/iphone-widget-light.png" width="362" alt="中号浅色小组件，五项周额度按重置时间排列">
  <img src="docs/images/iphone-widget-dark.png" width="362" alt="中号深色小组件，右上角标注上次更新时间">
</p>

### 网页小组件

<img src="docs/images/web-widget.png" width="744" alt="网页上的五个分段圆环，圈内标出距周额度重置的剩余时间">

两种组件使用同一份[虚构数据](examples/snapshot.json)。手机图由 [SwiftUI 视图](ios/Dashboard.swift) 渲染，网页图来自[可直接打开的示例 HTML](examples/quota.html)。

- **外圈**表示本周剩余额度，浅色内圈表示 5 小时剩余。来源未提供 5 小时窗口时只画外圈。
- **圈内倒计时**显示距周额度重置还有多久，例如 `3d 4h`。名称下方显示重置日期和时刻（北京时间）。不足一小时显示 `<1h`，已过重置时间显示「待刷新」。手机随组件刷新，网页日报按快照采集时间计算。未知时间排在最后。
- **Gemini Web** 的周剩余为 66%，当前窗口剩余为 82%。两项数值均可在网页上悬停查看。`0%` 表示已用尽，缺失值不按零处理。
- **底部 API 赠额**单列美元余额、原始赠额、剩余比例和到期日期。无读数时显示「未读取」。

## 选一种用法

| 目标 | 需要准备 | 从这里开始 |
| --- | --- | --- |
| 先看效果 | 浏览器 | 克隆后打开 `examples/quota.html` |
| 在终端查询或导出 JSON | Apple 芯片 Mac 和各平台账号 | [安装采集工具](#mac-采集工具) |
| 给已有网页嵌入组件 | Python 3.9+、一份额度 JSON | [生成 HTML](#生成-html) |
| 在外面用 iPhone 查看 | 采集 Mac、Linux 服务器、Xcode、iOS 17+ | [部署手机端](#部署手机端) |

```bash
git clone https://github.com/liang9886703/ai-quota-daily.git
cd ai-quota-daily
open examples/quota.html
```

以下命令均从仓库根目录运行。仅预览或渲染已有 JSON 时，无需安装采集工具或连接服务器。

## Mac 采集工具

需要系统 Python 3.9+、Google Chrome 和官方 Codex CLI。已有 Codex 登录可跳过 `codex login`。若 CLI 不在 PATH 中，先设置 `QUOTACHECK_CODEX_CLI` 为可执行文件的绝对路径。

```bash
bash collector/install.command
codex login
./collector/quota.command login agy
./collector/quota.command login grok
./collector/quota.command login gemini
```

安装器下载并校验 agy 和 Grok CLI。已有 `collector/bin` 可跳过安装。逐项完成登录，看到 Gemini 用量页后按 ⌘Q 退出专用 Chrome，再运行查询。

```bash
./collector/quota.command
umask 077
/usr/bin/python3 -B collector/quota_snapshot.py > snapshot.json
```

第一条命令在终端显示各来源的读数，最后一条会重新采集并写出一份[标准 JSON](examples/snapshot.json)。只需要 JSON 时可直接执行最后两行。浏览器登录资料、命令行凭据、真实快照和生成的个人网页均应留在本机。

| 来源 | 读取方式 | 组件显示 | 单项排查 |
| --- | --- | --- | --- |
| Codex | 官方 CLI 的 `account/rateLimits/read` | Codex | `./collector/quota.command codex` |
| Antigravity | `agy usage --json` | Claude/GPT、Antigravity 两组 | `./collector/quota.command agy` |
| Grok | `grok usage --json` | Grok | `./collector/quota.command grok` |
| Gemini 网页 | 专用无头 Chrome 读取用量页 | Gemini Web | `./collector/quota.command gemini` |

终端里 Gemini 网页显示原始已用比例，JSON 同时给出已用和剩余值。遇到 `auth` 重新登录对应来源，`chrome_in_use` 先退出专用 Chrome，`page_incomplete` 检查用量页能否完整加载。

### 可选的 OpenAI API 赠额

采集器在专用 Chrome 的最小化窗口中等待账单页加载，随后读取 [Credit grants](https://platform.openai.com/settings/organization/billing/credit-grants) 表格的 Balance 列。无需 API key。先在账单概览确认已关联订阅，并确认只有一笔有效赠额。该表没有逐笔标识赠额来源，采集器无法区分唯一一笔赠额是否来自其他活动。多笔有效记录时跳过，不合计充值余额或猜测来源。

1. 运行 `./collector/quota.command login api`，在新窗口登录并选中关联订阅的组织。确认发放日、余额、到期日后按 ⌘Q 退出专用实例。
2. 运行 `./collector/quota.command api` 核对读数。首次单独查询成功后，新启动的采集进程会包含该来源。专用资料保存在 `~/Library/Application Support/QuotaCheck/OpenAI`。
3. 运行 `./collector/quota.command disable api` 可以停止后续采集，保留登录。常驻进程需要重启。

如果日志出现 `verification_pending`，表示账单页仍在等待网站验证。本轮跳过赠额，其他来源照常上报。可用 `./collector/quota.command login api` 打开专用窗口完成验证，退出后重新查询。

启用后，已配置的日报或手机上报也会包含金额和日期。已部署的手机链路请先更新服务端的 `quota_wire.py` 并重启服务，再更新 Mac 采集任务和 iPhone 客户端。旧服务会拒绝带新字段的请求。旧快照仍可正常读取。

## 生成 HTML

[渲染器](web/render_quota.py) 把数据写进[基础模板](web/quota-widget.html)，生成可离线使用的单文件页面。先用示例验证，再将 `--json` 换成本机生成的 `snapshot.json`。

```bash
python3 -B web/render_quota.py \
  --html web/quota-widget.html \
  --json examples/snapshot.json \
  --output build/quota.html
open build/quota.html
```

省略 `--output` 时生成 `quotacheck-YYYY-MM-DD.html`。可加 `--date YYYY-MM-DD` 核对快照日期。输入错误时返回非零退出码，保留已有输出。网页只展示生成时的数据，更新时重新渲染即可。

把生成的文件放在宿主页面旁边，引入下面的 iframe。默认深色，示例使用浅色。宽度不超过 580 px 时自动切换为五行进度条。加载或点击组件时圆环转一圈，不会重新查询额度。

```html
<iframe title="剩余额度" src="./quota.html?theme=light" sandbox="allow-scripts"
        style="display:block;width:100%;max-width:720px;height:214px;border:0"></iframe>
```

## 部署手机端

```text
Mac 采集器 ──每 5 分钟经 SSH 上报──▶ Linux 内存服务 ◀──HTTPS GET── iPhone
                                       只保留最新一份
```

[从零部署手册](DEPLOY.md) 包含全部命令。按顺序验收每一段，先确认上报成功，再配置手机。

| 步骤 | 操作 | 验收 |
| --- | --- | --- |
| 1. 本地采集 | 按上文登录四个来源 | `snapshot.json` 的 `status` 为 `complete` |
| 2. [部署服务](DEPLOY.md#2-部署中转服务) | 在 Linux 安装 [Python 服务](server/quota_server.py) 和 [systemd 单元](server/quotacheck.service)，在现有 HTTPS 443 站点引入 [Nginx 配置](server/quotacheck.nginx) | 服务处于 active，存在 `/run/quotacheck/upload.sock` |
| 3. [配置上报](DEPLOY.md#3-配置受限-ssh-上传) | 给 Mac 配置受限 SSH 公钥，运行 [客户端](client/live_quota.py) 的 `--once`，再执行 `--install` | 日志出现 `uploaded`，下一轮采集时间推进 |
| 4. [核对接口](DEPLOY.md#4-验收只读接口) | 用覆盖公网 IPv4 的可信证书提供 `GET /v1/quota` | 匿名读取 403，公网写入 405，携带只读密钥读取 200 |
| 5. [安装 App](ios/INSTALL.md) | 打开 [Xcode 工程](ios/QuotaCheck.xcodeproj)，配置 IP、Bundle ID、Team 和共享组。连接手机按 ⌘R，打开 App 输入只读密钥 | 主屏幕添加「订阅额度」中号组件，核对上次更新时间 |
| 6. [可选自动续签](ios/INSTALL.md#mac-自动续签) | 已配对的 Mac 通过 USB 或局域网执行 [续签脚本](ios/renew_ios.py) | 核对两份描述文件有效期和设备构建号 |

手机可通过蜂窝网络或 Wi-Fi 查询。WidgetKit 正常时申请 30 分钟后刷新，数据为空或出错时申请 15 分钟后刷新，实际时间由 iOS 决定。右上角显示 **Mac 采集时间**。手机只读，点击不会触发 Mac 采集。

| 手机提示 | 含义与处理 |
| --- | --- |
| 等待 Mac 上报 | 服务刚启动或尚未收到数据，查看上报日志 |
| 数据较旧 | 手机查询时快照已超过 15 分钟，检查 Mac 是否休眠或离线 |
| 离线缓存 | 网络请求失败，仍显示上次成功的数据，检查网络和证书 |
| 无读取权限 | 在 App 中核对服务器地址和只读密钥 |

## 通用 JSON 组件

[完整快照](collector/quota_snapshot.py) 与[手机接口](server/quota_wire.py)面向不同用途。网页读取完整快照，手机只接收精简后的五项数值、时间及可选的 API 赠额。

- **完整快照**使用 UTF-8，`schema_version=2`。`date`、`collected_at` 按北京时间记录。`status` 为 `complete`、`partial` 或 `unavailable`。至少一个来源成功时命令返回 0，全部失败时仍输出 JSON 并返回 1。
- **各来源**在 `results` 下，键为 `codex`、`antigravity`、`grok`、`gemini_web`。启用 API 赠额后另有 `openai_api`，其 `windows[0].grant` 与手机接口同形。核对各自的 `status`、`stale` 和 `collected_at`。`windows[]` 包含 `label`、`remaining_percent`、`used_percent` 和带时区的 `reset_at`。未知重置时间为 `null`。
- **Python 调用**将 `collector/` 加入模块路径，调用 `quota_snapshot.collect()` 和 `quota_snapshot.encode(report)`。局部重查可传 `providers`、`report` 和 `fallback`。并发任务共用 `quota_snapshot.STATE / 'run.lock'` 排他锁。网络、TLS、超时或网页不完整时，单次采集等待 3 秒后重试一次。

### 接口

单线程服务仅在内存保存最新快照。Mac 通过 SSH 向私有 Unix 套接字提交 `PUT /v1/quota`，最多 8192 字节。成功返回 204，无效数据返回 400 并保留旧快照。iPhone 用只读 Bearer 密钥查询公网 `GET /v1/quota`。重启后返回 `{"collectedAt":null,"items":[]}`，下一次上报后恢复。

`collectedAt` 和 `resetAt` 使用 Unix 秒。`items` 含 `codex`、`claude`、`grok`、`antigravity` 和 `web`。每项只传 `id`、周剩余 `week`、周重置时间 `resetAt`、5 小时剩余 `fiveHour` 和网页当前剩余 `current`。百分比范围为 0–100，未知值为 `null`。

可选的顶层 `grant` 只含 `remainingCents`、`totalCents`（整数美分）和 `received`、`expires`（YYYY-MM-DD）。缺失、采集失败或历史读数不作为当前余额上报。

### Mac 通过 Tailscale 上报

可选用 Tailscale 替换 SSH 上报。保留 `--read-key-file`，将 systemd 的 `--ssh-upload` 换成 `--bind <服务端 Tailscale IPv4> --mac <Mac Tailscale IPv4> --port 2587`，重载 systemd 并重启服务。只允许指定 Mac 直连私网 2587。后端 2588 继续监听回环地址。

```bash
python3 -B client/live_quota.py --server "$SERVER_TAILSCALE_IP" --port 2587 --once
```

### 实时任务维护

SSH 和 Tailscale 均支持 `--once` 单次运行，省略时在前台每 300 秒采集。退出码 0 表示上传成功，1 表示失败，2 表示锁忙跳过。失败不排队。将 `--once` 换成 `--install` 可注册当前用户的 LaunchAgent，登录时立即执行，此后每 300 秒运行。升级或切换传输方式时重新执行 `--install`，可用 `--bin-dir` 指定已有的 agy 和 Grok 工具目录。

在安装命令中加上 `--local-widget`，每轮会用同一份读数更新 `~/Library/Application Support/QuotaCheck/Live/QuotaCheck.html`，无需重复查询。网页包含个人额度信息，仅供本机查看。打开后刷新页面即可查看最新一轮结果。重新安装时保留该参数。

升级时会沿用同一运行目录的已有任务名。旧安装先用 `launchctl list | grep -F .quotacheck-live` 查看实际名称，替换下方的 `label`。

```bash
label=local.quotacheck-live
service="gui/$(id -u)/$label"
base="$HOME/Library/Application Support/QuotaCheck/Live"
launchctl print "$service"
tail -n 5 "$base/job.log" "$base/job-error.log"
```

`Live/runtime` 是运行副本。`launchctl bootout "$service"` 可停止本次登录会话的任务。若以后也要停用，再移走 `~/Library/LaunchAgents/$label.plist`。旧版从 `scripts/bin` 安装的用户可以把已验证的两项工具迁到 `collector/bin`。原有运行副本无需移动。

## 离线测试

在 Mac 上执行。测试使用模拟账号数据、本机回环端口和临时目录，最后两行验证 Python 与 Swift 的数据格式一致。

```bash
/usr/bin/python3 -B -m unittest
testdir=$(mktemp -d)
swiftc ios/Quota.swift ios/Tests/main.swift -o "$testdir/contract"
/usr/bin/python3 -B -c 'import json, tests.test_live_quota as t; print(json.dumps(t.example()))' | "$testdir/contract"
```
