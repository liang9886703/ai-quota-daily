# QuotaCheck

每天在 Mac 上采集 Codex、Antigravity、Grok 和 Gemini 网页额度，把当天的 JSON 写入 Google Drive 同步目录。查询不发送模型提示词。日报交付端可单独使用本仓库的脚本和模板生成 HTML 组件。

## 采集和维护

见 [SKILL.md](SKILL.md)，包括账号登录、定时安装、失败补采、日志检查和 JSON 字段。首次安装采集器需要 Apple 芯片 Mac。已有的 LaunchAgent 使用用户应用支持目录中的运行副本，拉取代码不会自动重装。

## 生成额度组件

仅需 Python 3.9+ 标准库。将当日额度 JSON 的本地路径传给 `--json`，从仓库根目录运行。

```bash
day=2026-12-18
python3 scripts/render_quota.py \
  --html templates/quota-widget.html \
  --json "tasks/quotacheck-${day}.json" \
  --date "$day" \
  --output "build/quotacheck-${day}.html"
```

生成的 HTML 可以离线打开，支持 iframe 嵌入。程序只读输入，不上传网页。请勿提交个人登录数据、额度快照或本机运行文件。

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
