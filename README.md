# QuotaCheck

独立部署一套订阅额度小组件。Mac 采集 Codex、Antigravity、Grok 和 Gemini 网页额度，服务器只保留最新快照，iPhone 显示五项额度和采集时间。无需其他仓库，查询不发送模型提示词。

**首次部署从 [DEPLOY.md](DEPLOY.md) 开始。** 按顺序完成 Mac 查询、服务器、SSH 上传、iPhone 装机和可选的自动续签。手机用公网 HTTPS 443 查询，Mac 默认通过 SSH 写入。只取本地数据可以直接执行以下两节。

## Mac 采集工具

需要 Apple 芯片 Mac、系统 Python 3.9+、Chrome 和已登录的官方 Codex CLI。自定义 CLI 路径可先设置 `QUOTACHECK_CODEX_CLI`。在仓库根目录执行。

```bash
bash scripts/install.command
./scripts/quota.command login agy
./scripts/quota.command login grok
./scripts/quota.command login gemini
./scripts/quota.command
```

已有 scripts/bin 可跳过安装。安装器校验下载的 agy 和 grok 的哈希、签名。用户自行完成各项登录，Gemini 显示用量页后用 ⌘Q 退出专用 Chrome。Codex 需登录时执行 `codex login`。逐项诊断用 `./scripts/quota.command codex agy grok gemini` 的任意子集。不要把账号、密钥、签名或真实快照提交到版本库。

## 通用 JSON 组件

```bash
umask 077
/usr/bin/python3 -B scripts/quota_snapshot.py > snapshot.json
```

标准输出是 UTF-8 JSON。至少一个来源成功返回 0，全部失败时仍输出带错误状态的 JSON 并返回 1。程序不决定存储位置。需要复用代码时，将本仓库 scripts 加入 Python 模块路径，调用 `quota_snapshot.collect()`，用 `quota_snapshot.encode(result)` 得到 UTF-8 字节。调用方可传入 `providers`、已有 `report` 和备用的 `fallback` 结果映射实现局部重查。并发调用方应与命令行一样锁住 `quota_snapshot.STATE / 'run.lock'`。

- `schema_version=2`，`date` 和 `collected_at` 按北京时间记录。顶层 `status` 为 complete、partial 或 unavailable。
- `results` 包含 codex、antigravity、grok、gemini_web。按各项 `status`、`stale`、`collected_at` 判断有效性。每个窗口有 label、remaining_percent、used_percent、reset_at。0 是有效读数，未知重置时间为 null。
- 手机接口使用下文的精简结构。每个来源独立查询，瞬时错误会在 3 秒后重试一次。

## 离线测试

```bash
python3 -B -m unittest discover -s scripts -p 'test_*.py'
```

## 实时额度服务

服务端使用 Python 标准库，单进程、单线程，只保存内存里的最新快照。服务重启会清空数据，下一次上报才恢复。

### iPhone 只读查询路径

iPhone → 既有公网 IP 的 HTTPS 443 → Nginx 精确匹配 `GET /v1/quota` → 127.0.0.1:2588。其他路径沿用原有服务。后端独立校验方法和只读 Bearer 密钥。不要将后端端口或私网上报端口开放到公网。

- 服务端放置 `scripts/quota_server.py`、`scripts/quota_wire.py` 到 `/opt/quotacheck/`。使用 [systemd 单元](deploy/quotacheck.service)，由 `LoadCredential` 加载 `/etc/quotacheck/read-key`。该文件仅 root 可读，内容为 32 个随机字节的 64 位小写十六进制编码。换密钥后重启服务并在手机重新设置，旧数据会清空。
- 把 [Nginx 路径配置](deploy/quotacheck.nginx) 保存为 `/etc/nginx/snippets/quotacheck.conf`，在已有公网 IP 的 HTTPS server 块内加入 `include /etc/nginx/snippets/quotacheck.conf;`。该块首个 server_name 和证书均需匹配公网 IP。配置不新增监听端口。执行 `nginx -t` 通过后重载 Nginx，验证原服务仍可用。此路径无密钥返回 403，合法查询返回 200，PUT、POST、HEAD 等返回 405。通过 `systemctl status quotacheck` 和 `journalctl -u quotacheck` 排查异常。
- iPhone 的地址与签名信息放在 `ios/Local.xcconfig`。密钥在 App 内设置，保存在共享钥匙串，不能放进仓库、安装包、URL 或日志。详见 [装机说明](ios/INSTALL.md)。

### Mac 通过 SSH 上报

Mac 将精简快照从标准输入交给 SSH，远端固定执行 `curl`，向 `/run/quotacheck/upload.sock` 发送 `PUT /v1/quota`。只有返回 204 才算成功。公网 443 仍然只接受带密钥的 GET，没有新增 TCP 端口。上传不使用 iPhone 的只读密钥。

部署时一起更新两个 Python 文件和 systemd 单元，执行 `systemctl daemon-reload && systemctl restart quotacheck`。单元使用 `--ssh-upload` 和权限 0700 的运行目录，退出后由 systemd 清理套接字。远端需安装支持 Unix socket 的 `/usr/bin/curl`，SSH 账号需有权访问该目录和套接字。建议使用仅允许固定上传命令的专用 SSH 身份。先核实并保存主机指纹。客户端只用非交互认证，拒绝未知主机。若已在 SSH 配置中指定身份，可省略 `--identity`。

```bash
/usr/bin/python3 -B scripts/live_quota.py --ssh "$SSH_DEST" --identity "$SSH_KEY_PATH" --once
```

### Mac 通过 Tailscale 上报

Tailscale 就绪后，保留 `--read-key-file`，在同一进程的 ExecStart 将 `--ssh-upload` 换成 `--bind <服务器 Tailscale IPv4> --mac <Mac Tailscale IPv4> --port 2587`，重载 systemd 并重启。两个监听器共用一份内存。服务按 TCP 对端地址授权，不信任转发头。仅允许指定 Mac 通过 Tailscale 直连 2587，不给它配置公网转发。

```bash
python3 scripts/live_quota.py --server "$SERVER_TAILSCALE_IP" --port 2587
```

### 实时任务维护

- 两种传输方式都支持 `--once` 单次上报。省略时在前台每 300 秒采集一次。退出码 0 表示已上报，1 表示失败，2 表示采集锁忙。其他采集占锁时跳过本轮，上传前释放锁。失败不排队，下一轮重新采集。Mac 休眠或离线期间不会更新。
- 需要登录后自动上报时，完成上方 Mac 采集工具安装后，给实时命令加 `--install` 并去掉 `--once`。这会立即运行一次，随后由独立 LaunchAgent 每 300 秒调用一次。切换传输方式或升级时重新安装即可。运行副本和日志在 `~/Library/Application Support/QuotaCheck/Live/`。配置只保存 SSH 目标和密钥路径，勿把私钥写进参数或仓库。
- 用 `launchctl print "gui/$(id -u)/com.songskills.quotacheck-live"` 核对运行状态，查看 Live 目录的 `job.log` 和 `job-error.log` 排查失败。用 `launchctl bootout "gui/$(id -u)/com.songskills.quotacheck-live"` 停止当前会话的任务。若不再使用，同时移走 `~/Library/LaunchAgents/com.songskills.quotacheck-live.plist`，以免下次登录重新启动。
- 安装器优先用 `scripts/bin` 下的 agy 和 grok，升级时也可复用 Live/runtime/bin。已有工具用 `--bin-dir "/工具目录"` 指定。安装后独立运行于 Live/runtime。Codex 可用 `QUOTACHECK_CODEX_CLI` 指定。Gemini Web 每轮会启动无头 Chrome。采集只查询使用量，不发送模型对话。

### 接口

`PUT /v1/quota` 限 Mac，接收最多 8192 字节的 UTF-8 JSON，成功返回 204。无效数据返回 400，原快照不变。`GET /v1/quota` 在公网 443 上需只读密钥，返回 200 和最新快照。来源不符返回 403。单线程服务重启后返回 `{"collectedAt":null,"items":[]}`，直至下一次上报。

每次上报含 Unix 秒时间戳 `collectedAt` 和 `items` 数组。数组包含 `codex`、`claude`、`grok`、`antigravity`、`web` 各一项。每项含 `id`、周剩余 `week`、周重置 Unix 秒 `resetAt`、5 小时剩余 `fiveHour`、网页当前剩余 `current`。百分比范围 0–100，缺失或采集失败为 null，0 表示已用尽。不会上传账号、原始网页、登录凭证或原始文件。

在 Mac 上用同一份 Python 样本验证 Swift 解析和地址校验。

```bash
testdir=$(mktemp -d)
swiftc ios/Quota.swift ios/Tests/main.swift -o "$testdir/contract"
PYTHONPATH=scripts python3 -B -c 'import json, test_live_quota; print(json.dumps(test_live_quota.example()))' | "$testdir/contract"
```
