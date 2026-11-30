# V851S Linux Board · 喵喵派

一块基于全志 **V851S（sun8iw21p1）** 的 DIY Linux 小终端：480×800 MIPI 竖屏、6 个物理按键、摄像头、麦克风/喇叭、100M 网口、USB WiFi/ADB，运行 Tina/Linux + 纯 Python GUI。

> 本仓库包含：**板卡说明文档、GUI 源码、构建/烧录脚本、工具源码、发布说明**。  
> 仓库：<https://github.com/KanamiMiao/V851S_Linux_Board> · 硬件设计文件（原理图/PCB/BOM/Gerber）发布在嘉立创开源硬件平台：**[链接待补充]**。  
> 固件镜像在 GitHub Releases 下载（不进 Git 历史）。

![板卡照片](hardware/板卡照片/board_power_on.jpg)

## 特性（固件 v0.17.4）

- 无触摸、6 键（PA6–PA11）+ 可选 USB 键盘操作，纯 Python 直接写 `/dev/fb0`；
- 相机：实时预览、拍照（硬件 JPEG 优先，零黑屏快照）、边预览边录像（硬件 MJPEG + 麦克风声音，单文件 AVI）；
- 相册：缩略图网格、照片查看、视频播放（暂停/±5 秒/长按音量/进度条）、长按删除；
- 小说阅读、音乐播放、网络（有线/WiFi 扫描、屏上密码键盘、WPS）、系统信息/维护、设置；
- 480×800 MIPI-DSI 屏；100M 网口（默认 `192.168.2.88`）；USB WiFi（默认 `192.168.1.88`）；
- UDISK 数据分区 + overlay rootfs；`gui` 启动器支持失败自愈、命令行往返、UDISK 热更新。

## 快速开始

1. 下载 Release 镜像（见 [releases/README.md](releases/README.md)）；
2. 烧到 TF 卡 / 按 [刷机说明](docs/02-build/flashing.md) 写入；
3. 串口或 SSH 登录（默认 `root` 空密码，首次登录后请 `passwd root`），执行 `gui`；
4. 详细操作：[GUI 使用详解](docs/03-gui/usage.md)。

## 文档索引

| 文档 | 内容 |
|---|---|
| [hardware/板载资源.md](hardware/板载资源.md) | 主控/存储/接口/按键/分区/已知限制 |
| [hardware/焊接教程.md](hardware/焊接教程.md) | 手工焊接顺序、测试点电压/电阻 |
| [hardware/接口与引脚.md](hardware/接口与引脚.md) | 按键/串口/USB/屏幕/摄像头/音频引脚 |
| [docs/01-quick-start.md](docs/01-quick-start.md) | 上电、连接、第一次使用 |
| [docs/02-build/build-and-pack.md](docs/02-build/build-and-pack.md) | SDK 构建、打包命令大全 |
| [docs/02-build/flashing.md](docs/02-build/flashing.md) | 烧卡、板内刷 boot、恢复 |
| [docs/03-gui/usage.md](docs/03-gui/usage.md) | GUI 页面/按键/功能详解 |
| [docs/04-reference/commands.md](docs/04-reference/commands.md) | GUI 操作 ↔ 实际命令/API/文件对照 |
| [docs/05-development/architecture.md](docs/05-development/architecture.md) | 软件架构、MPP 预览/录像/拍照流程 |
| [docs/06-legal/licenses.md](docs/06-legal/licenses.md) | 许可证与第三方组件 |
| [docs/06-legal/release-checklist.md](docs/06-legal/release-checklist.md) | **发布前安全检查（凭据/隐私）** |

## 仓库结构

```
V851S_Linux_Board/
├── hardware/            # 板卡文档与照片（设计文件在嘉立创）
├── docs/                # 构建/烧录/GUI/参考/开发/法律
├── software/
│   ├── v851s_ui/        # 当前 GUI（v0.17.4，纯 Python）
│   ├── system/          # gui 启动器、S99gui、看门狗、部署脚本
│   ├── tools/imgview/   # imgview / imgthumb / mjpegplay 源码
│   └── mpp/             # 定制预览/录像 sample 源码与配置
├── scripts/             # 构建/部署/烧录/发布脚本
├── releases/            # Release 说明（镜像本体在 GitHub Releases）
└── assets/              # 文档图片
```

## 硬件开源

原理图、PCB、BOM、Gerber、装配图将发布到嘉立创开源硬件平台：  
**链接：`TODO`（待发布）**  
说明见 [hardware/README.md](hardware/README.md)。

## 版本与发布

- 当前固件：**v0.17.4**（镜像 md5 `1253f5b78e133d0c8f2af685cc1b8519`，2026-11-30）
- Release 资产命名/校验方式见 [releases/README.md](releases/README.md)

## 许可证

- 软件代码：MIT（见 [LICENSE](LICENSE)）
- 文档：CC BY-SA 4.0（见 [docs/06-legal/licenses.md](docs/06-legal/licenses.md)）
- 硬件设计：以嘉立创工程页面标注的许可证为准
- 第三方组件：见 [docs/06-legal/third-party.md](docs/06-legal/third-party.md)

> 本项目是个人 DIY 项目，按“现状”提供，不提供任何明示或暗示担保；上电/焊接/刷机有风险，请自行评估。
