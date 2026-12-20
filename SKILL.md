---
name: ai-quota-daily
description: Install, maintain or troubleshoot the independent macOS QuotaCheck schedule, and read its dated Google Drive JSON for Codex, Antigravity, Grok and Gemini web usage in a morning report.
---

# AI 额度快照

这是独立的 macOS LaunchAgent。官方 Codex CLI 通过 `codex app-server --stdio` 调用 `account/rateLimits/read`，Antigravity 和 Grok 执行 `usage`，专用 Chrome 只打开 Gemini 用量页。采集、重试和同步均不发模型提示词。Google Drive 桌面版负责同步。晨报可按日期读取这个独立输入。

## 读取当日数据

从 [Drive tasks 文件夹](https://drive.google.com/drive/folders/1e_Ru5Hg6WVn11KUzYbyD99UAER10WY46) 精确查找 `quotacheck-YYYY-MM-DD.json`，日期按北京时间计算。用 Drive 连接器按原文件下载，读取返回文件引用或本地物化路径中的 UTF-8 JSON。校验文件内 `date` 与目标日期一致。当天文件缺失时注明缺失，引用历史值时写明原日期。

| `results` 下的键 | 数据含义 |
| --- | --- |
| `codex` | 官方 CLI 用本机 ChatGPT 登录读取的订阅额度，`source=codex_cli`。可能只返回每周窗口 |
| `antigravity` | Antigravity 的 Gemini、Claude/GPT 两组，各自可能返回 5 小时和每周窗口 |
| `grok` | Grok CLI 的套餐窗口。只有同一个共享套餐才能用作 Cursor 共享池参考 |
| `gemini_web` | Gemini 网页独立的当前用量和每周用量，原始比例为已用 |

- `schema_version: 2` 时，按每个服务的 `windows[].label` 和 `remaining_percent` 展示剩余比例，`used_percent` 为已用比例。两者范围是 0–100。保留 v1 的 `percent`、`percent_kind`、`resets_at_text`。读取 v1 时，`percent_kind=used` 需用 100 减去 `percent`；`remaining` 可直接取值。
- `reset_at` 是带时区的 ISO 8601 时间。原文只有时分或日期无法确定时保留 `null` 和原文。缺失窗口表示未知，0% 是有效读数。
- 顶层 `collected_at` 是最近一轮的启动时间。**展示时采用各服务的 `collected_at`**，同一天可能有不同采集时点。v1 只有顶层时间。服务的 `collection` 表示该读数来自定时、手动或补采，`last_attempt_at` 是最近尝试时间，`attempts` 是该服务当天的累计尝试次数。
- 顶层 `status` 为 `complete`、`partial` 或 `unavailable`，按最近成功的服务数区分四项、部分、零项。每项成功表示至少一个窗口可读。服务 `status=ok` 且 `stale=false` 方可作为本次有效读数。失败时优先保留当天成功值，首次查询失败时可沿用前一日的成功值。此时 `stale=true`，引用必须注明原采集时间。无可用历史时 `windows=[]`。
- 顶层 `collection` 区分 `manual` 与 `scheduled`。单独补采沿用该批次类型，`last_run=repair`。当天同名文件更新，引用时附该文件链接。采集器仅写 `tasks`，晨报自行决定如何展示。

## 安装与启动

需要 Apple 芯片 Mac、系统 Python 3.9+、Chrome、已登录 ChatGPT 的 Codex CLI，以及已登录的 Google Drive 桌面版。确认系统时区为上海。在 Finder 找到上述 `tasks` 的同步路径，进入本技能目录执行。

```bash
bash scripts/install.command
./scripts/quota.command login agy
./scripts/quota.command login grok
./scripts/quota.command login gemini
./scripts/quota.command
```

安装器复用本机官方 Codex CLI，仅下载并校验 Antigravity 和 Grok 的固定版本、哈希和签名。已有 `scripts/bin` 时跳过下载。按官方页面登录。Gemini 看到用量页后用 ⌘Q 退出专用实例。已有 QuotaCheck 安装时可向下方命令追加 `--quota-command "/原安装目录/quota.command"`，只复用其相邻 `bin` 中的 `agy` 和 `grok`。调度器使用本技能附带的新版查询代码。

安装调度时依次检查 `PATH` 和 ChatGPT、Codex 应用内置的 CLI，将可执行文件绝对路径写入 LaunchAgent。自定义位置可先执行 `export QUOTACHECK_CODEX_CLI="/绝对路径/codex"` 指定。CLI 移动后重新安装调度。用 `./scripts/quota.command codex` 单查，确认能读到窗口。历史快照及失败时沿用的读数保留原始来源。

```bash
/usr/bin/python3 -B scripts/install_schedule.py --drive-folder "/替换为本机同步目录/tasks" --run-now
```

首次试跑用 `--run-now`，升级并补齐当天缺项用 `--retry-failed`，常规升级可省略这两个参数。安装器将运行文件复制到用户应用支持目录，重载同一 LaunchAgent。每天北京时间 06:30 采集，06:45、07:00、07:15 只补查失败项。网络、TLS、超时和 Gemini 未加载出用量时，单轮内等待 3 秒再试一次。用 `--hour 6 --minute 30` 调整起点，随后三轮仍相隔 15 分钟。

Mac 需要登录该用户。登录、唤醒或每 15 分钟检查时，若错过采集则合并补一次，成功项跳过。当天完全关机时无法获取当天读数。终轮仍有失败时当天可手动补采。Drive 暂不可写时保留 `pending/`，下次检查只补交文件，不重复已成功的查询。

## 日常维护

```bash
state="$HOME/Library/Application Support/QuotaCheck/Daily"
service="gui/$(id -u)/com.songskills.quotacheck-daily"
launchctl print "$service"
tail -20 "$state/logs/$(TZ=Asia/Shanghai date +%F).jsonl"
"$state/runtime/quota.command" codex agy
```

- 本地按日保存最近 30 天的脱敏查询日志，包含服务名、模式、每次耗时（毫秒）和错误类别。`network`、`tls`、`timeout` 检查网络及代理，`auth` 检查登录，`forbidden`、`rate_limit` 检查权限和限流，`chrome_in_use` 退出专用 Chrome，`page_incomplete` 查看用量页，`parse_error` 检查输出格式，`command_failed` 检查命令安装和单项执行。旧版未记录的原因显示 `unknown`。
- 单项诊断使用上面的运行时命令，参数任选 `codex agy grok gemini`，只在终端展示。重新登录用 `codex login` 或运行时命令加 `login agy`、`login grok`、`login gemini`。
- 补查缺项执行 `touch "$state/retry-failed"` 后执行 `launchctl kickstart "$service"`。手动重查四项时改为 `touch "$state/run-now"`。定时轮次单独记录，手动查询不会重置定时进度。
- `submitted-to-drive/` 表示已写入本机同步目录并读回一致。首次部署、更新和排障时，在云端核对当天同名文件、服务时间和 MD5。若本机已提交但云端缺失，检查 Drive 客户端同步状态。
- 升级代码时重新运行安装调度命令。更换二进制版本时在新目录执行安装，验证查询后再切换。离线回归执行 `/usr/bin/python3 -B scripts/test_daily_quota.py`。
- 暂停时依次执行 `launchctl disable "$service"`、`launchctl bootout "$service"`。恢复时重新运行安装调度命令。卸载时暂停后移除 `~/Library/LaunchAgents/com.songskills.quotacheck-daily.plist` 和上述 `Daily` 目录，先确认 `pending/` 没有待交的文件。专用浏览器配置和云端历史独立保存。

## 实时上报与 iPhone 小组件

用 `/usr/bin/python3 -B scripts/live_quota.py --ssh "$SSH_DEST" --identity "$SSH_KEY_PATH" --once` 单次采集并从 SSH 标准输入上传，服务端写入本机 Unix 套接字。也可用 `--server "$SERVER_TAILSCALE_IP"` 代替 SSH 参数。需要每五分钟自动上报时将 `--once` 换成 `--install`，使用独立的 `com.songskills.quotacheck-live`。启动、切换、停用和接口字段见 [README 的实时额度服务](README.md#实时额度服务)。

iPhone 通过公网 HTTPS 443 的 `GET /v1/quota` 带只读密钥查询最近五项额度与采集时间。缺失值为 null，服务重启后等待下一次上报。实时任务不写日报，日报只读原有每日 JSON。

## iPhone 开发签名维护

独立的 `com.songskills.quotacheck-renew` 负责续签。用 `scripts/renew_ios.py --install` 配置，运行副本位于 `~/Library/Application Support/QuotaCheck/Renewal/`。到期前 48 小时开始尝试更新，剩余 12 小时内失败时在 Mac 提醒。参数、检查与停用步骤见 [Mac 自动续签](ios/INSTALL.md#mac-自动续签)。续签不调用采集、上传或日报任务。
