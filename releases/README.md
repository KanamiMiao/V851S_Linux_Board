# 发布说明（Releases）

## 为什么不把镜像放进 Git

整机镜像约 54MB，且每次迭代都会变；放进 Git 历史会让仓库迅速膨胀。  
**镜像请上传到 GitHub Releases**，本目录只放版本说明与校验信息。

## 当前版本

| 版本 | 日期 | 镜像 md5 | 说明 |
|---|---|---|---|
| v0.17.4 | 2026-11-30 | `1253f5b78e133d0c8f2af685cc1b8519` | 硬件拍照、自适应码率、WiFi 密码、相册修复 |

## 资产命名

```
v851s_linux_lizard_uart0_v<版本>.img.zst   # 首选（zstd 压缩）
v851s_linux_lizard_uart0_v<版本>.img       # 未压缩
*.md5 / *.sha256                          # 校验文件
```

示例：

```sh
md5sum v851s_linux_lizard_uart0.img > v851s_linux_lizard_uart0_v0.17.4.img.md5
sha256sum v851s_linux_lizard_uart0.img > v851s_linux_lizard_uart0_v0.17.4.img.sha256
zstd -19 -T0 v851s_linux_lizard_uart0.img -o v851s_linux_lizard_uart0_v0.17.4.img.zst
```

## Release 内容建议

- 标题：`v0.17.4 — 硬件拍照 / 高分辨率录像`
- 附件：镜像（压缩）、md5、sha256
- 正文：
  - 主要变更（摘自 `CHANGELOG.md`）
  - 已知问题
  - 烧录链接：[docs/02-build/flashing.md](../docs/02-build/flashing.md)
  - 对应源码 tag/commit
- 发布后把下载链接补充到根 README。

## 发布前检查

建议按 [发布前安全检查清单](../docs/06-legal/release-checklist.md) 检查 SSH host key、UDISK 个人数据等。  
**WiFi 凭据由作者决定**：作者为开发方便选择保留，公开镜像会暴露对应密码；建议使用访客网络/独立密码。

## 上传方式

GitHub 网页：Releases → Draft a new release → 选 tag → 上传附件；  
或使用 `gh release create v0.17.4 dist/* --title ... --notes-file ...`。

## 版本号规则

- 主版本：大功能/硬件版本变化；
- 次版本：功能迭代（当前 0.17.x）；
- 修订号：修复类；
- 镜像版本 ↔ GUI `VERSION` ↔ 本表一致。
