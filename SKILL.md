---
name: ai-quota-daily
description: 采集 Mac 上的 AI 订阅额度，导出 JSON，生成可嵌入网页的 HTML 小组件，或部署内存服务、iPhone WidgetKit 小组件和自动续签。
---

# QuotaCheck

按目标选择入口。已有 JSON 时直接渲染即可。只有部署手机端才需要[完整部署流程](DEPLOY.md)，先确认目标 Mac、服务器上的 HTTPS IPv4 入口、设备和签名团队。密钥由用户在本机管理，避免回显、写入 URL 或放进包里。

| 任务 | 入口 | 验收 |
| --- | --- | --- |
| 登录和诊断 | [采集工具](README.md#mac-采集工具) | 四个来源都能查询，可选 [API 赠额](README.md#可选的-openai-api-赠额) |
| 输出本地 JSON | `/usr/bin/python3 -B collector/quota_snapshot.py` | 检查各来源状态和采集时间 |
| 生成网页组件 | [渲染说明](README.md#生成-html) | 传入模板和 JSON，确认浏览器显示五项额度 |
| 部署和验证中转 | [服务器与 SSH](DEPLOY.md#2-部署中转服务) | 匿名查询 403，公网写入 405，带密钥查询 200 |
| 每五分钟上报 | [实时任务维护](README.md#实时任务维护) | Live/job.log 显示 uploaded，服务端时间推进 |
| 安装、信任和添加小组件 | [安装说明](ios/INSTALL.md) | App 和中号组件显示有效额度 |
| 更新签名 | [Mac 自动续签](ios/INSTALL.md#mac-自动续签) | 两份描述文件都延长，手机构建号递增 |

网页离线验证可用 `python3 -B web/render_quota.py --html web/quota-widget.html --json examples/snapshot.json --date 2026-04-09 --output build/quota.html`。实际生成时更换输入、日期和输出路径，检查退出码。采集数据字段和调用方式见[通用 JSON 组件](README.md#通用-json-组件)。

排障依次检查本地单项查询、SSH 任务日志、服务器入站和 HTTPS 返回、手机密钥与采集时间。网络或 TLS 错误先检查连通性，auth 重新登录，chrome_in_use 退出专用实例，page_incomplete 检查用量页。不要为排障开放公网写入。发布前运行 [离线测试](README.md#离线测试)。
