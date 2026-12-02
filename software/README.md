# 软件源码（开发者参考）

> 普通用户不需要这里的任何内容；烧录 Release 镜像即可使用。  
> SDK 编译/维护者发布流程暂不随公开仓库提供。

| 目录 | 内容 |
|---|---|
| `v851s_ui/` | 当前 GUI 源码（Python，v0.17.4） |
| `system/` | 板上启动器、init 脚本、USB/状态灯脚本 |
| `tools/imgview/` | imgview、imgthumb、mjpegplay 的 C 源码 |
| `mpp/` | 定制 eyesee-mpp 预览/录像 sample 源码与配置 |

这些源码用于阅读/审计/二次开发；构建需要完整的 Tina SDK 工具链，步骤不在用户文档范围。
