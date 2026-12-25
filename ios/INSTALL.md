# iPhone 订阅额度小组件

这是用于自签安装的 Xcode 工程，包含主 App 和中号 WidgetKit 扩展，适用于 iOS 17 及以上。

1. 在 Mac 上用完整 Xcode 打开 `QuotaCheck.xcodeproj`。选择 QuotaCheck scheme。
2. 在 `ios/Local.xcconfig` 里设置 `QUOTA_IP`（只填公网 IPv4）、`QUOTA_BUNDLE`（唯一 Bundle ID）和 `DEVELOPMENT_TEAM`（团队 ID）。文件由 Git 忽略，不能填写密钥。HTTPS 使用默认端口 443。

   ```xcconfig
   QUOTA_IP = 203.0.113.8
   QUOTA_BUNDLE = com.example.MyQuota
   DEVELOPMENT_TEAM = YOURTEAMID
   ```

   以上为示例。将三项替换成自己的值后再构建。

3. 在 Xcode 的 Settings → Accounts 登录 Apple ID。两个 target 的 Signing & Capabilities 都选择同一 Team，启用自动签名并勾选同一个 App Group（默认 group. 加上 QUOTA_BUNDLE）。如 ID 已被占用，修改 Local.xcconfig 里的 QUOTA_BUNDLE 并重新确认两个 target。
4. 连接 iPhone，按系统提示信任电脑、启用开发者模式。在 Xcode 选择该 iPhone，按 ⌘R 安装并打开主 App。
5. 若提示未受信任，在手机「设置 → 通用 → VPN 与设备管理」核对自己的开发者和 App 后信任。打开 App，确认地址为预期的公网 IP、HTTPS 默认端口 443 和路径 /v1/quota，展开“设置只读密钥”，由用户填入服务器 `/etc/quotacheck/read-key` 对应的 64 位内容并保存。请勿把密钥发送到聊天或提交到仓库。
6. 长按 iPhone 主屏幕添加“订阅额度”中号组件。“等待 Mac 上报”表示查询成功但服务器暂无快照。“无读取权限”请检查密钥。“连接失败”请核对公网地址、路径和证书。

正常情况下申请每 30 分钟刷新，空数据或错误时申请每 15 分钟刷新，具体由 iOS 调度。App 和小组件都只自动查询。上次更新显示 Mac 采集时的北京时间。断网时标示离线缓存，收到空快照时清空历史值。

外圈为周额度，内圈为 5 小时额度。圈内显示距周额度重置的剩余时间，名称下方显示重置日期和时刻。按周额度重置时间排序，未知的排在最后。底部显示 UTC 自然月消费、100 美元预算及剩余或超支金额。无数据、断网或跨月时显示暂无。手机只读汇总，不需要 OpenAI 凭据。

## 命令行装机

以下方式可代替图形界面的构建安装，并明确保留自动续签需要的路径。先完成账号登录、配置文件和设备配对。在仓库根目录执行，按设备列表设置 IPHONE_UDID。使用 xctrace 显示的设备 UDID。Xcode 若提示平台缺失，先在设置的 Components 中安装对应 iOS 平台。

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
xcrun xctrace list devices
export IPHONE_UDID="替换为真机UDID"
export CONFIGURED_IOS_DIRECTORY="$PWD/ios"
build_dir=$(mktemp -d)
xcodebuild -project ios/QuotaCheck.xcodeproj -scheme QuotaCheck -configuration Debug \
  -destination "platform=iOS,id=$IPHONE_UDID" -derivedDataPath "$build_dir" \
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration build
export INSTALLED_QUOTACHECK_APP="$build_dir/Build/Products/Debug-iphoneos/QuotaCheck.app"
codesign --verify --deep --strict "$INSTALLED_QUOTACHECK_APP"
xcrun devicectl device install app --device "$IPHONE_UDID" "$INSTALLED_QUOTACHECK_APP"
xcrun devicectl device info apps --device "$IPHONE_UDID" --bundle-id "$(plutil -extract CFBundleIdentifier raw -o - "$INSTALLED_QUOTACHECK_APP/Info.plist")"
```

核对结果后完成上方第 5、6 步。需要续签时留在同一个终端执行下一节。

## Mac 自动续签

适用于已经从此工程安装并信任的个人开发版本。先确认 Xcode 登录正常、设备已配对、开发者模式开启。首次设置要提供实际装机的签名包、对应的已配置工程目录以及 iPhone 的 UDID。从仓库根目录执行下面的命令。只在本机填写变量。

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
xcrun xctrace list devices
/usr/bin/python3 -B ios/renew_ios.py --install \
  --device "$IPHONE_UDID" --project "$CONFIGURED_IOS_DIRECTORY" --app "$INSTALLED_QUOTACHECK_APP"
```

安装器核对手机上的版本及构建号、描述文件的设备和团队、两个签名及共享组，并试编译。它在用户目录保存独立的工程副本和到期记录。续签沿用该副本，保留 Bundle ID 和共享组，递增构建号。不要把此目录、开发描述文件或个人配置提交到仓库。脚本不保存 Apple 账号密码，不会卸载 App。

### 调度和通知

Mac 登录时和每小时运行一次，正常期每日记录状态。到较早一份描述文件到期前 48 小时开始尝试，失败后下个小时重试。手机可通过 USB 或已配对的局域网连接。若剩余不足 12 小时且失败，将请求 macOS 显示本地通知，每 12 小时最多一次。通知受系统权限和专注模式影响。Mac 关机、休眠或用户未登录时无法执行。出行前留出 Mac 和手机同时在线的时间。

Xcode 默认可复用[本地描述文件](https://developer.apple.com/help/account/provisioning-profiles/edit-download-or-delete-profiles)。构建期间只暂存团队、设备和目标标识完全匹配且未延长有效期的旧缓存，结束后恢复。仅当两份新文件都延长、尚余 48 小时以上，并且签名和共享组通过验证时，才允许覆盖安装。安装后从设备读回构建号。Apple 未签发新文件、手机离线、账号需重新登录等情况下可能无法按时续签。

### 检查和维护

在 iPhone 上打开「订阅额度」，查看「只读服务」下方的版本和构建号。成功续签会递增构建号，版本号可以保持不变。再检查 App 能否显示最新额度以及主屏幕小组件是否仍在。采集时间与签名到期时间彼此独立，到期时间在 Mac 的续签日志中核对。

旧安装先用 `launchctl list | grep -F .quotacheck-renew` 查看已有任务名，替换下方的 `label`。

```bash
base="$HOME/Library/Application Support/QuotaCheck/Renewal"
label=local.quotacheck-renew
job="gui/$(id -u)/$label"
launchctl print "$job"
tail -20 "$base/job.log" "$base/error.log"
/usr/bin/python3 -B "$base/renew_ios.py" --preflight
/usr/bin/python3 -B "$base/renew_ios.py" --check
```

`--preflight` 只检查连接、构建和签名，不安装。`--check` 立即检查，仍遵守 48 小时限制。出现 `retry` 时先解锁手机、用数据线连接并检查 Xcode 账号及设备状态。若手机上的版本已改变，任务会停止覆盖。换机或手动升级 App 时先停用任务，备份并移走原运行目录与 plist，再用新装机包重新执行安装步骤。

暂停用 `launchctl disable "$job"` 后执行 `launchctl bootout "$job"`。恢复用 `launchctl enable "$job"` 后执行 `launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"`。请在构建和安装结束后再停用任务。
