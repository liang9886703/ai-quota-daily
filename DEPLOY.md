# 从零部署「订阅额度」

目标链路为 Mac 采集 → SSH → Linux 内存服务 → HTTPS 443 → iPhone App 与中号小组件。只需要这一份仓库。命令默认从仓库根目录运行，标有服务器的代码段在 Linux 上执行。每一步先确认成功再继续。

## 1. 准备环境

- Mac 需要 Apple 芯片、Python 3.9+、完整 Xcode、Chrome 和已登录的 Codex CLI。按照 [Mac 采集工具](README.md#mac-采集工具) 安装、登录并核对四个来源。运行 `/usr/bin/python3 -B collector/quota_snapshot.py` 查看各项 status。不要把真实数据粘贴进工单。
- Linux 需要 systemd（支持 LoadCredential 和 DynamicUser）、Python 3.9+、OpenSSH、Nginx、OpenSSL 和支持 Unix socket 的 /usr/bin/curl。准备一个现有的 HTTPS IPv4 入口，证书需覆盖该 IP 并被 iPhone 信任，配置好自动续期。没有可用证书时先解决 TLS，保留证书校验。下文沿用原有 443 站点。
- iPhone 需要 iOS 17+，可配对的 Xcode 版本和自己的 Apple 开发团队。用户需亲自完成各账号登录、设备信任、开发者模式、签名确认与首次只读密钥录入。
- 在 Mac 本地设置 `SERVER_IP`（公网 IPv4）和 `SSH_ADMIN`（管理用 SSH 目标），核实服务器主机指纹。示例默认上传使用受限公钥，私钥不离开 Mac。已有实例先核对路径、备份旧配置，保留密钥，不要重复授权。

## 2. 部署中转服务

Mac 端把下面四个文件通过管理通道放入服务器的独立暂存目录。暂存路径由服务器生成，复制成功后终端会显示该目录，供下一步使用。

```bash
stage=$(ssh "$SSH_ADMIN" 'mktemp -d /tmp/quotacheck.XXXXXXXX')
test -n "$stage" && scp server/quota_server.py server/quota_wire.py \
  server/quotacheck.service server/quotacheck.nginx "$SSH_ADMIN:$stage/" && printf '%s\n' "$stage"
```

服务器进入上述暂存目录，以管理员身份执行。首次生成的只读密钥需由用户安全地转交给自己的 iPhone。只把密钥写到受限文件，不打印到终端。

```bash
set -eu
install -d -m 755 /opt/quotacheck /etc/nginx/snippets
install -d -m 700 /etc/quotacheck
if [ ! -e /etc/quotacheck/read-key ]; then
  (umask 077; openssl rand -hex 32 > /etc/quotacheck/read-key)
fi
test "$(wc -c < /etc/quotacheck/read-key)" -ge 64
install -m 644 quota_server.py quota_wire.py /opt/quotacheck/
install -m 644 quotacheck.service /etc/systemd/system/
install -m 644 quotacheck.nginx /etc/nginx/snippets/quotacheck.conf
systemctl daemon-reload
systemctl enable quotacheck
systemctl restart quotacheck
systemctl is-active quotacheck
test -S /run/quotacheck/upload.sock
```

在已经提供该 IP 的 HTTPS server 块内添加一次 `include /etc/nginx/snippets/quotacheck.conf;`，确保 server_name 第一项等于该 IPv4。执行 `nginx -t && systemctl reload nginx` 并确认原有路径仍可访问。只允许指定路径 GET。保留后端监听 127.0.0.1:2588，勿把 2587、2588 或 Unix 套接字公开。服务重启后首份上报到达前只有空快照。异常先查 `journalctl -u quotacheck -n 30`。

## 3. 配置受限 SSH 上传

在 Mac 上为定时任务准备专用密钥。选择后台进程可读的路径，如 ~/.ssh 下的专用文件。避免 Documents 目录的后台读取限制。首次部署如已有该密钥，先核对公钥指纹和用途。

```bash
export SSH_DEST="root@$SERVER_IP"
export SSH_KEY_PATH="$HOME/.ssh/quotacheck_live_ed25519"
mkdir -p "$HOME/.ssh"
if [ ! -e "$SSH_KEY_PATH" ] && [ ! -e "$SSH_KEY_PATH.pub" ]; then
  ssh-keygen -t ed25519 -N '' -C quotacheck-live-upload-only -f "$SSH_KEY_PATH"
fi
ssh-keygen -lf "$SSH_KEY_PATH.pub"
```

`/run/quotacheck` 为动态服务用户私有目录（0700）。在允许受限公钥的服务器上，管理员可为有访问权的账号配置如下 **一整行** authorized_keys，替换末尾公钥为该 Mac 的 .pub 内容。示例使用 root 仅执行固定命令，必须保留 restrict 和 command，禁止用普通管理密钥跑定时任务。若服务器禁用 root SSH，使用能访问套接字的受限运行账号并调整 SSH_DEST，不要放宽 SSH 全局策略。保留已有授权，不要重复添加。

```text
restrict,command="/usr/bin/curl -q --noproxy '*' --unix-socket /run/quotacheck/upload.sock -fsS --max-time 10 -o /dev/null -w '%{http_code}' -X PUT --data-binary @- http://localhost/v1/quota" ssh-ed25519 REPLACE_WITH_PUBLIC_KEY quotacheck-live-upload-only
```

**预算与中转兼容性**。新版 `quota_wire.py` 接受独立的 `budgetUSD`，可先升级中转再升级客户端。使用仅接受固定 100 美元的旧中转时，在 Mac 的 `Costs/` 下创建空文件 `legacy-relay`，并在手机工程的 `Local.xcconfig` 将 `QUOTA_BUDGET_USD` 设为与 Mac 的 `Costs/budget-usd` 一致的整数，重新签名安装 App 和组件。兼容模式只在发送时恢复旧协议的固定预算字段，实际消费保持原值。新版 App 对旧协议使用本地配置，旧 App 会继续显示 100 美元。中转更新后移走标记，手机优先使用新协议的顶层预算。勿提交个人配置。

**切换 API 月消费**。先核实[所选费用入口及授权](README.md#可选的-openai-api-月消费)，备份服务器两个 Python 文件、Mac 的 Live 和 Daily 运行副本及对应 plist，留存原有手机工程和签名配置。备份仅保存在受限目录。保持旧版采集运行。部署新版 `quota_server.py` 和 `quota_wire.py` 并重启服务，确认原有读写路径正常后再更新 iPhone。已有兼容的中转和手机时可直接更新 Mac。按所选入口创建空的 `Costs/scli` 或配置固定任务，运行 `./collector/quota.command api` 单独验收后更新 Mac 运行副本。检查后台生成的 `latest.json` 中 `results.openai_api` 的状态，单项查询不会验证 launchd 的文件访问权限。Mac 安装命令加 `--local-widget` 可同步生成私有网页。

若要回滚，先移走非敏感的任务名文件，确认后续上报不带费用。按需恢复备份的程序和任务定义，重启对应服务。旧采集器可能仍会使用原网页登录配置，恢复旧版前应先停用它的网页来源。无需回填历史快照或修改其他来源。

第一次连接前通过可信管理通道核对并保存 SSH_DEST 的主机公钥。用该密钥输入无效快照时应收到 400，不能执行其他命令。随后在 Mac 执行一次真实采集，再注册任务。已有任务升级时跳过单次采集。使用日报集成时由私有安装器统一升级。

```bash
/usr/bin/python3 -B client/quotacheck.py --ssh "$SSH_DEST" --identity "$SSH_KEY_PATH" --once
/usr/bin/python3 -B client/quotacheck.py --ssh "$SSH_DEST" --identity "$SSH_KEY_PATH" --install
label=local.quotacheck
launchctl print "gui/$(id -u)/$label"
tail -5 "$HOME/Library/Application Support/QuotaCheck/job.log"
```

两次应分别返回 uploaded 和注册成功。等首轮自动任务结束后查看退出码 0 和新的 uploaded 时间。单次与定时模式都不会发送模型消息。可选的 Tailscale 路径和暂停、升级方式见 [README](README.md#mac-通过-tailscale-上报)。

## 4. 验收只读接口

Mac 上验证两条请求分别得到 403、405。若出现证书错误或重定向，检查证书、IP 和 Nginx 配置。

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "https://$SERVER_IP/v1/quota"
curl -sS -X PUT -o /dev/null -w '%{http_code}\n' "https://$SERVER_IP/v1/quota"
```

在服务器管理员终端设置同一个 SERVER_IP，并在发送授权头前确认这是自己的地址。以下命令从本机文件读取凭据，只打印采集时间和有效项数量。

```bash
export SERVER_IP
python3 - <<'PY'
import http.client, json, os
from pathlib import Path
key = Path('/etc/quotacheck/read-key').read_text().strip()
conn = http.client.HTTPSConnection(os.environ['SERVER_IP'], timeout=10)
conn.request('GET', '/v1/quota', headers={'Authorization': 'Bearer ' + key})
r = conn.getresponse()
assert r.status == 200, r.status
data = json.loads(r.read(8193))
assert data['collectedAt'] and len(data['items']) == 5
print(data['collectedAt'], sum(any(x[k] is not None for k in ('week', 'fiveHour', 'current')) for x in data['items']))
PY
```

若服务器无法经公网访问自己，可以在可信 Mac 上对用户已安全保存的只读文件运行同样检查。401/403 检查密钥，空数组检查上报，某项为空检查对应登录。比较两轮 collectedAt 是否推进。

## 5. 装机和续签

转到 [ios/INSTALL.md](ios/INSTALL.md)，配置服务器 IP、唯一 Bundle ID 和 Team，构建并安装主 App，验证 WidgetKit 扩展、只读密钥及构建号。再根据需要安装自动续签任务。不要把私钥或只读密钥放入工程。交付时记录两端版本、上次上报时间、手机显示的构建号、两份签名到期时间以及待用户确认的步骤。
