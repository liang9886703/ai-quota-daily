# iPhone 订阅额度小组件

这是用于自签安装的 Xcode 工程，包含主 App 和中号 WidgetKit 扩展，适用于 iOS 17 及以上。

1. 在 Mac 上用完整 Xcode 打开 `QuotaCheck.xcodeproj`。选择 QuotaCheck scheme。
2. 私人分发包内已附 `Local.xcconfig`。若从 GitHub 检出，请在本目录新建该文件，填写 `QUOTA_IP = 服务器公网IPv4` 和 `QUOTA_BUNDLE = 自己唯一的BundleID`，HTTPS 使用默认端口 443。不要填写密钥。
3. 在 Xcode 的 Settings → Accounts 登录 Apple ID。两个 target 的 Signing & Capabilities 都选择同一 Team，启用自动签名并勾选同一个 App Group（默认 group. 加上 QUOTA_BUNDLE）。如 ID 已被占用，修改 Local.xcconfig 里的 QUOTA_BUNDLE 并重新确认两个 target。
4. 连接 iPhone，按系统提示信任电脑、启用开发者模式。在 Xcode 选择该 iPhone，按 ⌘R 安装并打开主 App。
5. 展开“设置只读密钥”，从本机单独保存的只读密钥文件复制 64 位内容并保存。确认地址为预期的公网 IP、HTTPS 默认端口 443 和路径 /v1/quota。请勿把密钥发送到聊天或提交到仓库。
6. 长按 iPhone 主屏幕添加“订阅额度”中号组件。“等待 Mac 上报”表示查询成功但服务器暂无快照。“无读取权限”请检查密钥。“连接失败”请核对公网地址、路径和证书。

正常情况下申请每 30 分钟刷新，空数据或错误时申请每 15 分钟刷新，具体由 iOS 调度。App 和小组件都只自动查询。上次更新显示 Mac 采集时的北京时间。断网时标示离线缓存，收到空快照时清空历史值。

外圈为周额度，内圈为 5 小时额度，Web 当前剩余单列。按周额度重置时间排序，重置时间未知的排在最后。
