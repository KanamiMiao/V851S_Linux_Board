# 系统脚本

| 文件 | 装机路径 | 作用 |
|---|---|---|
| `gui` | `/usr/bin/gui` | GUI 启动器：选版本、失败回落、命令行往返 |
| `S99gui` | `/etc/init.d/S99gui` | 开机启动 GUI/预览/咪头/USB 模式/日志轮转 |
| `S97dropbear-wd` | `/etc/init.d/S97dropbear-wd` | SSH 看门狗（22 端口，5s） |
| `usbmode.sh` | `/usr/bin/usbmode.sh` | USB HUB/ADB 模式切换 |
| `statusled.sh` | `/usr/bin/statusled.sh` | 状态灯心跳（旧版独立脚本） |

这些脚本已包含在镜像中；普通用户不需要安装/修改。源码仅供阅读/排障。
