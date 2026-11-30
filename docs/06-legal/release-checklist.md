# 发布前安全检查清单

> 公开镜像前建议逐项检查。最容易泄露的是 SSH host key、日志和 UDISK 用户数据。  
> **WiFi 凭据由作者决定**：本项目作者选择保留开发用 WiFi 凭据以方便开发；如果你也选择保留，第一节可跳过。  
> 但请知晓：镜像公开 = 任何下载者都能看到 WiFi 密码并尝试连接，建议使用独立访客网络/独立密码。

## 1. 镜像内的 WiFi 凭据（可选：作者决定保留）

当前开发用 SDK overlay 里可能包含真实 WiFi 配置，例如：

```text
openwrt/target/v851s/v851s-lizard/busybox-init-base-files/etc/wpa_supplicant.conf
```

请替换为**不含任何真实 SSID/密码**的模板（或删除后由用户首次配置）：

```text
ctrl_interface=/var/run/wpa_supplicant
update_config=1
# 发布镜像默认不包含 WiFi 凭据；请通过 GUI 网络页或 wpa_cli 连接
```

并检查备份/残留文件：

```sh
grep -rInaE 'ssid=|psk=' $SDK_DIR/openwrt/target/v851s/v851s-lizard/busybox-init-base-files/etc/ | head
find $SDK_DIR/openwrt/target/v851s/v851s-lizard/busybox-init-base-files/etc -iname '*wpa*' -o -iname '*wifi*'
```

## 2. SSH / 密钥

- 删除镜像中的 `/etc/dropbear/*host_key*`（首次启动重新生成）；
- 不要提交 `tools/board_key`、`id_rsa`、`authorized_keys` 等私钥/公钥到仓库；
- 不要在文档中出现可用的主机密码/私钥。

## 3. UDISK / 用户数据

构建镜像时若包含 UDISK 内容，确认不含：

- `/mnt/UDISK/DCIM`（照片/录像）；
- `/mnt/UDISK/Music`、`books`、`fonts`（个人文件）；
- `/mnt/UDISK/ui.cfg`（含个人配置/位置）、`gui/current/previous`、`gui/fail_count`；
- `/mnt/UDISK/.thumb_cache`、`.novel_pos.json`、`.music_lib.json`；
- 日志 `v851s_ui.log`、`gui_err.log`。

## 4. 仓库/文档

- 检查 `docs/05-development/legacy/` 里的历史笔记是否含密码、手机号、MAC、内网 IP、个人路径；
- 用 `git log -p` 检查历史提交是否已含凭据（如已推送，需重写历史/换仓库）；
- 不要提交 SDK 压缩包、`eyesee-mpp.tar.xz`、备份目录；
- 屏幕规格书/原理图等第三方资料确认版权后再放 Release/嘉立创。

## 5. 镜像构建

- 从干净 SDK/干净 overlay 构建，不复用本地 `out/` 缓存；
- 构建后挂载/解包抽查 `/etc/wpa_supplicant.conf`、`/etc/dropbear`、`/mnt/UDISK`；
- 生成 md5/sha256 并写入 Release；
- 首次启动验证：无 WiFi 凭据时系统能正常启动，用户可通过 GUI 连接。

## 6. 公开后

- 默认 root 空密码只适合本地调试；在 README/Release 明确提示用户首次登录后 `passwd root`；
- 若镜像带默认 WiFi AP/密码，发布前改为随机/无默认值。

## 一键检查（示例）

```sh
grep -rInaE 'ssid=|psk=|BEGIN .*PRIVATE KEY|123456' \
  --exclude-dir=.git --exclude='*.ttf' --exclude='*.png' .
```
