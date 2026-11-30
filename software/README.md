# 软件源码

| 目录 | 内容 |
|---|---|
| `v851s_ui/` | 当前 GUI（Python，v0.17.4） |
| `system/` | 启动器、init 脚本、部署/系统维护脚本 |
| `tools/imgview/` | imgview、imgthumb、mjpegplay 的 C 源码 |
| `mpp/` | 定制 eyesee-mpp 预览/录像 sample 源码与配置 |

## 运行时目录（板上）

| 路径 | 内容 |
|---|---|
| `/usr/share/v851s_ui` | 出厂 GUI（镜像内） |
| `/mnt/UDISK/gui/current` | 热更新 GUI |
| `/usr/bin/gui` | 启动器 |
| `/etc/init.d/S99gui` | 开机自启 |
| `/etc/init.d/S97dropbear-wd` | SSH 看门狗 |

## 构建

- GUI：纯 Python，无编译；`python3 -m py_compile` 即可校验；
- C 工具：`tools/imgview/build.sh`（需 SDK 交叉工具链）；
- MPP sample：见 `mpp/README.md`（需 eyesee-mpp 源码/库）。
