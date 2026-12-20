#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $(uname -sm) == "Darwin arm64" ]] || { echo "仅适用于 Apple 芯片 Mac"; exit 1; }
/usr/bin/python3 -c 'import sys;assert sys.version_info >= (3,9)'
/usr/bin/python3 -B -c 'from quota import find_codex; find_codex() or exit("请先安装官方 Codex CLI，或设置 QUOTACHECK_CODEX_CLI")'
if [[ -e bin ]]; then echo 'bin 已存在。如需重新安装，请解压到新目录。'; exit 1; fi
tmp=$(mktemp -d "$PWD/.install.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin"
fetch() {
  echo "下载并校验 $1"
  curl --proto '=https' --proto-redir '=https' --retry 2 -fsSL "$2" -o "$tmp/$1"
  echo "$4  $tmp/$1" | shasum -a "$3" -c -
}
fetch agy.tar.gz https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.32-6473668667244544/darwin-arm/cli_mac_arm64.tar.gz 512 deb377d78df310c2a03dfa93092bc56f20db4152a14d9eda9f81615334a2808f3869e27b4ddc63985dcabc23e88169f5b4a73db9aa26f9b93a3a3069dca09ec6
fetch grok https://x.ai/cli/unified/agent-host-2.0.21-macos-aarch64 256 c4f9068969649f2b16253efd237348d93f34dd06d4f423422e756f149a8662e9
tar -xzf "$tmp/agy.tar.gz" -C "$tmp/bin" antigravity
mv "$tmp/bin/antigravity" "$tmp/bin/agy"
mv "$tmp/grok" "$tmp/bin/grok"
chmod +x "$tmp/bin/"{agy,grok} quota.command
for exe in grok agy; do codesign --verify --strict "$tmp/bin/$exe"; done
mv "$tmp/bin" bin
echo '已安装到当前文件夹。按 README.md 登录后在仓库根目录运行 ./collector/quota.command'
