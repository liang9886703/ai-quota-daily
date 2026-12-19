# QuotaCheck

每天在 Mac 上采集 Codex、Antigravity、Grok 和 Gemini 网页额度，把当天的 JSON 写入 Google Drive 同步目录。查询不发送模型提示词。采集完成后，由下游任务读取当天的 JSON。

## 采集和维护

见 [SKILL.md](SKILL.md)，包括账号登录、定时安装、失败补采、日志检查和 JSON 字段。首次安装采集器需要 Apple 芯片 Mac。已有的 LaunchAgent 使用用户应用支持目录中的运行副本，拉取代码不会自动重装。

每日数据文件名为 `quotacheck-YYYY-MM-DD.json`，日期按北京时间计算。请勿提交个人登录数据、额度快照或本机运行文件。

## 从 song-skills 使用

在 [song-skills](https://github.com/liang9886703/song-skills) 根目录运行以下命令，检出父仓库指定的版本。

```bash
git submodule update --init --recursive -- scheduler/ai-quota-daily
cd scheduler/ai-quota-daily
```

两个私有仓库均需要读取权限。修改本项目时先将改动提交到本仓库的 `main`，再在父仓库提交更新后的子模块指针。

## 离线测试

```bash
python3 -B -m unittest discover -s scripts -p 'test_*.py'
```

## 实时额度服务

每日归档、实时上报和手机查询互相独立。服务端使用 Python 标准库，单进程、单线程，只保存内存里的最新快照。服务重启会清空数据，下一次上报才恢复。

### iPhone 只读查询路径

iPhone → 既有公网 IP 的 HTTPS 443 → Nginx 精确匹配 `GET /v1/quota` → 127.0.0.1:2588。其他路径沿用原有服务。后端独立校验方法和只读 Bearer 密钥。不要将后端端口或私网上报端口开放到公网。

- 服务端放置 `scripts/quota_server.py`、`scripts/quota_wire.py` 到 `/opt/quotacheck/`。使用 [systemd 单元](deploy/quotacheck.service)，由 `LoadCredential` 加载 `/etc/quotacheck/read-key`。该文件仅 root 可读，内容为 32 个随机字节的 64 位小写十六进制编码。换密钥后重启服务并在手机重新设置，旧数据会清空。
- 把 [Nginx 路径配置](deploy/quotacheck.nginx) 保存为 `/etc/nginx/snippets/quotacheck.conf`，在已有公网 IP 的 HTTPS server 块内加入 `include /etc/nginx/snippets/quotacheck.conf;`。该块首个 server_name 和证书均需匹配公网 IP。配置不新增监听端口。执行 `nginx -t` 通过后重载 Nginx，验证原服务仍可用。此路径无密钥返回 403，合法查询返回 200，PUT、POST、HEAD 等返回 405。通过 `systemctl status quotacheck` 和 `journalctl -u quotacheck` 排查异常。
- iPhone 的地址与签名信息放在 `ios/Local.xcconfig`。密钥在 App 内设置，保存在共享钥匙串，不能放进仓库、安装包、URL 或日志。详见 [装机说明](ios/INSTALL.md)。

### Mac 私网上报

当前 systemd 单元仅启用查询。Tailscale 就绪后，保留 `--read-key-file`，在同一进程的 ExecStart 追加 `--bind <服务器 Tailscale IPv4> --mac <Mac Tailscale IPv4> --port 2587`，重载 systemd 并重启。两个监听器共用一份内存。服务按 TCP 对端地址授权，不信任转发头。仅允许指定 Mac 通过 Tailscale 直连 2587，不给它配置公网转发。

```bash
python3 scripts/live_quota.py --server "$SERVER_TAILSCALE_IP" --port 2587
```

- 常驻进程启动后立即采集，随后每 300 秒采集一次。也可加 `--once` 单次上报，交由外部调度。退出码 0 表示已上报，1 表示失败，2 表示采集锁忙。每日任务占锁时跳过本轮，上传前释放锁。失败不排队，下一轮重新采集。Mac 休眠或离线期间不会更新。
- Mac 优先用 `scripts/bin` 的 agy 和 grok，缺失时取每日任务的 `~/Library/Application Support/QuotaCheck/Daily/runtime/bin`。Codex 可用 `QUOTACHECK_CODEX_CLI` 指定。Gemini Web 每轮会启动无头 Chrome。采集只查询使用量，不发送模型对话。

### 接口

`PUT /v1/quota` 限 Mac，接收最多 8192 字节的 UTF-8 JSON，成功返回 204。无效数据返回 400，原快照不变。`GET /v1/quota` 在公网 443 上需只读密钥，返回 200 和最新快照。来源不符返回 403。单线程服务重启后返回 `{"collectedAt":null,"items":[]}`，直至下一次上报。

每次上报含 Unix 秒时间戳 `collectedAt` 和 `items` 数组。数组包含 `codex`、`claude`、`grok`、`antigravity`、`web` 各一项。每项含 `id`、周剩余 `week`、周重置 Unix 秒 `resetAt`、5 小时剩余 `fiveHour`、网页当前剩余 `current`。百分比范围 0–100，缺失或采集失败为 null，0 表示已用尽。不会上传账号、原始网页、登录凭证或日报文件。

在 Mac 上用同一份 Python 样本验证 Swift 解析和地址校验。

```bash
testdir=$(mktemp -d)
swiftc ios/Quota.swift ios/Tests/main.swift -o "$testdir/contract"
PYTHONPATH=scripts python3 -B -c 'import json, test_live_quota; print(json.dumps(test_live_quota.example()))' | "$testdir/contract"
```
