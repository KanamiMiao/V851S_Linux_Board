# 镜像下载

镜像约 54MB，放在 **GitHub Releases**，不放进 Git 历史。

- 下载页：<https://github.com/KanamiMiao/V851S_Linux_Board/releases>
- 当前版本：**v0.17.4**（2026-11-30）
- 当前镜像 md5：`1253f5b78e133d0c8f2af685cc1b8519`

> Release 附件待作者上传；如果页面为空，请先联系作者。

## 下载哪个文件

| 文件 | 说明 |
|---|---|
| `*.img` | 完整镜像，用 dd/balenaEtcher 写入 TF 卡 |
| `*.img.zst` | zstd 压缩版，解压后得到 `.img` |
| `*.md5` / `*.sha256` | 校验文件 |

校验示例：

```sh
md5sum v851s_linux_lizard_uart0_v0.17.4.img
sha256sum v851s_linux_lizard_uart0_v0.17.4.img
```

## 烧录

见 [烧录说明](../docs/02-flashing.md)。

## 历史版本

| 版本 | 日期 | 说明 |
|---|---|---|
| v0.17.4 | 2026-11-30 | 硬件拍照、录像码率自适应、WiFi 密码键盘、相册返回修复 |

## 说明

- 镜像内置开发用 WiFi 配置，首次使用建议在网络页改成自己的 WiFi；
- 默认 root 空密码，首次登录后请 `passwd root`；
- 刷机会清空 UDISK（用户数据），先备份照片/录像/书/音乐。
