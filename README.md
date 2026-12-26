# QuotaCheck · AI 订阅额度

默认查看五项订阅额度，按**周额度最早重置的时间**排序。开始一项长任务前，先看哪组额度快要重置，再看它的 5 小时额度是否够用。Mac 读取已有账号的用量信息，查询过程不向模型发送提示词。

[采集源码](collector/quota.py) · [JSON 入口](collector/quota_snapshot.py) · [HTML 模板](web/quota-widget.html) · [渲染脚本](web/render_quota.py) · [手机端部署](DEPLOY.md) · [Agent 操作指南](SKILL.md)

### iPhone 桌面小组件

<p>
  <img src="docs/images/iphone-widget-light.png" width="362" alt="中号浅色小组件，五项周额度按重置时间排列">
  <img src="docs/images/iphone-widget-dark.png" width="362" alt="中号深色小组件，右上角标注上次更新时间">
</p>

### 网页小组件

<img src="docs/images/web-widget.png" width="744" alt="网页上的五个分段圆环，圈内标出距周额度重置的剩余时间">

两种组件使用同一份[虚构数据](examples/snapshot.json)。手机图由 [SwiftUI 视图](ios/Dashboard.swift) 渲染，网页图展示私有组件，示例月消费为虚构金额。[普通网页示例](examples/quota.html)不带费用。

- **外圈**表示本周剩余额度，浅色内圈表示 5 小时剩余。来源未提供 5 小时窗口时只画外圈。
- **圈内倒计时**显示距周额度重置还有多久，例如 `3d 4h`。名称下方显示重置日期和时刻（北京时间）。不足一小时显示 `<1h`，已过重置时间显示「待刷新」。手机随组件刷新，网页日报按快照采集时间计算。未知时间排在最后。
- **Gemini Web** 的周剩余为 66%，当前窗口剩余为 82%。两项数值均可在网页上悬停查看。`0%` 表示已用尽，缺失值不按零处理。
- **私有 API 月预算**可在 Mac 设置，默认 100 美元。显示本月已消费和预算剩余，超支则显示超预算金额。没有可靠数据时显示「消费暂无」。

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
/usr/bin/python3 -B client/quotacheck.py --once
/usr/bin/python3 -B collector/quota_snapshot.py > snapshot.json
```

第一条命令在终端显示各来源的读数，未安装任务时用 `--once` 采集一次。已安装时改用 `--refresh` 触发同一任务，等采集时间推进后再导出。最后一条只读取已有快照。浏览器登录资料、命令行凭据、真实快照和生成的个人网页均应留在本机。

| 来源 | 读取方式 | 组件显示 | 单项排查 |
| --- | --- | --- | --- |
| Codex | 官方 CLI 的 `account/rateLimits/read` | Codex | `./collector/quota.command codex` |
| Antigravity | `agy usage --json` | Claude/GPT、Antigravity 两组 | `./collector/quota.command agy` |
| Grok | `grok usage --json` | Grok | `./collector/quota.command grok` |
| Gemini 网页 | 专用无头 Chrome 读取用量页 | Gemini Web | `./collector/quota.command gemini` |

终端里 Gemini 网页显示原始已用比例，JSON 同时给出已用和剩余值。遇到 `auth` 重新登录对应来源，`chrome_in_use` 先退出专用 Chrome，`page_incomplete` 检查用量页能否完整加载。

### 可选的 OpenAI API 月消费

用 [Costs API](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs) 读取指定组织的费用。每次固定查询区间从 UTC 月初到查询时刻，左闭右开，日桶 `1d`，固定任务按 `next_page` 翻页。十进制累加 `amount.value`，保留带符号的调整，忽略 `list_amount`。显示的时间是查询截止时间，官方费用记录可能延迟。

- 每月 1 日北京时间 **08:00** 切换 UTC 月。北京时间 1 日 06:30 的采集仍属上一个 UTC 月，与本地自然月、个人账单日可能不同。在 `~/Library/Application Support/QuotaCheck/Costs/budget-usd` 写入以美元为单位的正整数（范围 1 到 999999），下一轮生效。缺省值为 100。配置无效时不显示金额。剩余值等于预算减消费，不代表可用资金或平台硬限额。
- [组织报告权限](https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs)需要目标组织的 Admin API key 和 Usage API 读取权限。旧网页登录状态和普通项目密钥都不能启用这个来源。

两种本机入口任选一种，默认都关闭。不要同时配置 `scli` 和 `task`。采集进程不读取密钥，任一入口失败都不会尝试另一入口。

- **scli**　在本机安装并授权 `~/.local/bin/scli` 后，用 `scli check openai admin` 验证注入。在 `~/Library/Application Support/QuotaCheck/Costs/`（0700）创建名为 `scli` 的空文件（0600）以启用，移走该文件即可停用。首次启用或更新 scli 后，重新运行原安装命令。安装器将已授权的用户端程序复制到 `runtime/bin/scli`（0700），避免后台访问文稿目录中的软链接目标。不会复制凭据或修改系统授权。仅子进程执行 `scli openai admin GET organization/costs?…`。请求 31 个日桶，覆盖一个 UTC 月。由于该入口不返回组织响应头，如遇分页，整次查询作废。自动采集启用后，费用会随私有快照发往已配置的手机中转。
- **固定任务**　在已有授权的固定任务中执行独立的 [费用读取程序](collector/costs.py)。固定命令使用 `/usr/bin/python3 -IS` 和经审核的脚本绝对路径。只将目标组织的 Admin key 对应的 Secret UUID 映射为 `OPENAI_ADMIN_KEY`。无需 Project key 或组织 ID。分页响应若标明不同组织，整次查询作废。不要向采集主进程、浏览器、SSH 子进程、plist 或仓库传递密钥。
- 本机适配器调用 `~/.codex/skills/agent-use-secrets/scripts/run.py`，仅传固定任务名。管理员将审核后的脚本装到 `/usr/local/libexec/agent-bws/<任务名>.py`，以独立非管理员用户执行，策略的 `args` 只固定一个字符串，即采集用户的十进制 UID。只允许该用户调用这个固定任务。授权完成后，在采集用户的 `~/Library/Application Support/QuotaCheck/Costs/` 下写入非敏感的 `worker-uid`（执行用户的十进制 UID），最后写入 `task`（已授权任务名），目录 0700，文件 0600。通过临时 Unix 套接字互验用户身份，只回传汇总或固定错误码。未配置时，自动任务只查询四个原有来源。移走任务名文件可停用，常驻进程需要重启。
- 用 `./collector/quota.command api` 单独验证，不触发上报。仅显示汇总或固定错误码。`costs_unconfigured` 检查任务配置和注入，`costs_wrapper` 检查授权与运行用户，`costs_auth` 检查只读权限，`costs_org` 检查组织匹配，`costs_empty` 表示尚无费用记录。无记录、权限不足、币种异常、缺页或解析失败均显示暂无。只有接口明确返回有效零费用才显示零。
- 只在私有本机组件和认证手机通道显示金额。通用 HTML 渲染不带费用。不要分享本机完整 JSON、私有 HTML 或设备缓存。升级与回滚见 [部署说明](DEPLOY.md#3-配置受限-ssh-上传)。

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
        style="display:block;width:100%;max-width:720px;height:174px;border:0"></iframe>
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
| 3. [配置上报](DEPLOY.md#3-配置受限-ssh-上传) | 给 Mac 配置受限 SSH 公钥，运行 [客户端](client/quotacheck.py) 的 `--once`，再执行 `--install` | 日志出现 `uploaded`，下一轮采集时间推进 |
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

[完整快照](collector/quota_snapshot.py) 与[手机接口](server/quota_wire.py)面向不同用途。网页读取完整快照，手机只接收各订阅的名称、颜色、数值、时间及可选的 API 月消费。

- **完整快照**使用 UTF-8，`schema_version=2`。`date`、`collected_at` 按北京时间记录。`status` 为 `complete`、`partial` 或 `unavailable`。至少一个来源成功时命令返回 0，全部失败时仍输出 JSON 并返回 1。
- **各来源**在 `results` 下，键为 `codex`、`antigravity`、`grok`、`gemini_web`。私有采集启用月消费后另有 `openai_api`，其 `windows[0].costs` 与手机接口同形。核对各自的 `status`、`stale` 和 `collected_at`。`windows[]` 包含 `label`、`remaining_percent`、`used_percent` 和带时区的 `reset_at`。未知重置时间为 `null`。
- **Python 调用**将 `collector/` 加入模块路径，调用 `quota_snapshot.collect()` 和 `quota_snapshot.encode(report)`。局部重查可传 `providers`、`report` 和 `fallback`。定时和手动刷新统一经 launchd 调度，只有该任务写入最新快照。网络、TLS、超时或网页不完整时，单次采集等待 3 秒后重试一次。

### 接口

单线程服务仅在内存保存最新快照。Mac 通过 SSH 向私有 Unix 套接字提交 `PUT /v1/quota`，最多 8192 字节。成功返回 204，无效数据返回 400 并保留旧快照。iPhone 用只读 Bearer 密钥查询公网 `GET /v1/quota`。重启后返回 `{"collectedAt":null,"items":[]}`，下一次上报后恢复。

`collectedAt` 和 `resetAt` 使用 Unix 秒。`items` 含 `codex`、`claude`、`grok`、`antigravity` 和 `web`。每项只传 `id`、周剩余 `week`、周重置时间 `resetAt`、5 小时剩余 `fiveHour` 和网页当前剩余 `current`。百分比范围为 0–100，未知值为 `null`。

可选的顶层 `costs` 只含 `month`（UTC 年月）、`asOf`（查询截止 Unix 秒）、`spentUSD`（十进制字符串）和 `budgetUSD`（整数美元）。新版私有接口另有顶层 `budgetUSD`，没有费用明细时也能单独展示预算。缺失、失败或跨月时不沿用历史消费。

### Mac 通过 Tailscale 上报

可选用 Tailscale 替换 SSH 上报。保留 `--read-key-file`，将 systemd 的 `--ssh-upload` 换成 `--bind <服务端 Tailscale IPv4> --mac <Mac Tailscale IPv4> --port 2587`，重载 systemd 并重启服务。只允许指定 Mac 直连私网 2587。后端 2588 继续监听回环地址。

```bash
python3 -B client/quotacheck.py --server "$SERVER_TAILSCALE_IP" --port 2587 --once
```

### 实时任务维护

[唯一入口](client/quotacheck.py) 默认运行一次。用 `--install` 注册登录即运行、随后每 300 秒启动的单个 LaunchAgent。需要网页时加 `--local-widget`，需要上报时加 SSH 或 Tailscale 参数。已安装时用 `--refresh` 触发原任务，避免并行写入。退出码 0 表示命令执行成功，各来源状态以快照为准。每轮原子替换 `~/Library/Application Support/QuotaCheck/latest.json`，权限 0600。此文件可能包含费用，仅供本地使用。

### 增减订阅

在 [providers.json](providers.json) 选择插件，重新安装后生效。每个键对应 `collector/providers/quotacheck_<键>.py`。插件按 [接口](collector/quotacheck_interface.py) 导出 `PROVIDER`，声明采集函数、数据类型和订阅列表。用 `quota_common.window` 生成百分比窗口，标准类型为 `weekly`、`5h`、`current`。一次查询返回多组时用 `Subscription.group` 匹配标签前缀，参考 [Antigravity](collector/providers/quotacheck_antigravity.py)。名称和颜色只使用静态元数据。私有费用插件还需要固定任务授权。

中转支持最多 24 个唯一订阅 ID。中号组件超过五项时展示最早重置的四项和其余数量，App 横向浏览全部。升级先更新中转和手机，再更新采集端。旧版中转会拒收带名称和颜色的新格式。

在安装命令中加上 `--local-widget`，每轮会用同一份读数更新 `~/Library/Application Support/QuotaCheck/QuotaCheck.html`，无需重复查询。网页包含个人额度信息，仅供本机查看。打开后刷新页面即可查看最新一轮结果。重新安装时保留该参数。

现有日报用户请使用原私有集成的升级入口，保留投递配置。独立安装只迁移指向旧运行路径的上报任务。

```bash
label=local.quotacheck
service="gui/$(id -u)/$label"
base="$HOME/Library/Application Support/QuotaCheck"
launchctl print "$service"
tail -n 5 "$base/job.log" "$base/job-error.log"
```

`runtime` 是运行副本。`launchctl bootout "$service"` 可停止本次登录会话的任务。若以后也要停用，再移走 `~/Library/LaunchAgents/$label.plist`。旧版从 `scripts/bin` 安装的用户可以把已验证的两项工具迁到 `collector/bin`。原有运行副本无需移动。

## 离线测试

在 Mac 上执行。测试使用模拟账号数据、本机回环端口和临时目录，最后两行验证 Python 与 Swift 的数据格式一致。

```bash
/usr/bin/python3 -B -m unittest
testdir=$(mktemp -d)
swiftc ios/Quota.swift ios/Tests/main.swift -o "$testdir/contract"
/usr/bin/python3 -B -c 'import json, tests.test_live_quota as t; print(json.dumps(t.example()))' | "$testdir/contract"
```
