# 系统脚本

| 文件 | 装机路径 | 作用 |
|---|---|---|
| `gui` | `/usr/bin/gui` | GUI 启动器：选版本、失败回落、命令行往返 |
| `S99gui` | `/etc/init.d/S99gui` | 开机启动 GUI/预览/咪头/USB 模式/日志轮转 |
| `S97dropbear-wd` | `/etc/init.d/S97dropbear-wd` | SSH 看门狗（22 端口，5s） |
| `usbmode.sh` | `/usr/bin/usbmode` | USB HUB/ADB 模式切换 |
| `statusled.sh` | `/usr/bin/statusled` | 状态灯心跳（旧版独立脚本） |

这些脚本已包含在镜像中；普通用户不需要安装/修改。源码仅供阅读/排障。

> v0.17.5 起 `usbmode host`（HUB/WiFi 模式）会同时启动 `adbd` 的 TCP 监听 5555，
> 因此无线 ADB 与 USB WiFi 可同时使用；adbd 常驻内存约 580KB。
> （`ADB_TRANSPORT_PORT=5555`，见 `usbmode.sh`。）
