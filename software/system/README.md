# 系统脚本

| 文件 | 装机路径 | 作用 |
|---|---|---|
| `gui` | `/usr/bin/gui` | GUI 启动器：选版本、失败回落、命令行往返 |
| `S99gui` | `/etc/init.d/S99gui` | 开机启动 GUI/预览/咪头/USB 模式/日志轮转 |
| `S97dropbear-wd` | `/etc/init.d/S97dropbear-wd` | SSH 看门狗（22 端口，5s） |
| `usbmode.sh` | `/usr/bin/usbmode.sh` | USB HUB/ADB 模式切换 |
| `statusled.sh` | `/usr/bin/statusled.sh` | 状态灯心跳（旧版独立脚本） |
| `image_install.sh` | 主机脚本 | 把 GUI/脚本安装进 SDK 板级 overlay |

安装到 SDK（PC 上）：

```sh
SDK_DIR=~/tina-v853-open ./software/system/image_install.sh
```

之后在 SDK 里 `./build.sh openwrt_rootfs && ./build.sh pack`。
