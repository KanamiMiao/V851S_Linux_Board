# V851S Linux Board · 喵喵派

一块基于全志 **V851S（sun8iw21p1）** 的 DIY Linux 小终端：480×800 MIPI 竖屏、6 个物理按键、摄像头、麦克风/喇叭、100M 网口、USB WiFi/ADB，运行 Tina/Linux + 纯 Python GUI。

> 本仓库面向**使用者**：焊接、烧录镜像、使用板卡。  
> 硬件设计文件（原理图/PCB/BOM/Gerber）发布在嘉立创开源硬件平台：**[嘉立创开源工程](https://oshwhub.com/eda_xmaobrkph/project_xxfjurcx)**。  
> 镜像下载见 [releases/README.md](releases/README.md)（GitHub Releases）。

![板卡照片](hardware/板卡照片/board_power_on.jpg)

## 特性（固件 v0.17.4）

- 无触摸、6 键（PA6–PA11）+ 可选 USB 键盘操作；
- 相机：实时预览、拍照（硬件 JPEG 优先）、边预览边录像（硬件 MJPEG + 麦克风声音，单文件 AVI）；
- 相册：缩略图网格、照片查看、视频播放（暂停/±5 秒/长按音量/进度条）、长按删除；
- 小说阅读、音乐播放、网络（有线/WiFi 扫描、屏上密码键盘、WPS）、系统信息/维护、设置；
- 480×800 MIPI-DSI 屏；100M 网口（默认 `192.168.2.88`）；USB WiFi（默认 `192.168.1.88`）；
- UDISK 数据分区；`gui` 启动器支持失败自愈、命令行往返。

## 快速开始

1. 按 [焊接教程](hardware/焊接教程.md) 焊板（成品板可跳过）；
2. 从 GitHub Releases 下载镜像（见 [releases/README.md](releases/README.md)）；
3. 按 [烧录说明](docs/02-flashing.md) 写到 TF 卡；
4. 上电 → 串口/SSH 登录 → `gui`；
5. 详细操作见 [GUI 使用详解](docs/03-gui/usage.md)。

默认地址：USB WiFi `192.168.1.88`，网口 `192.168.2.88`。默认 root 空密码，首次登录后请 `passwd root`。

## 文档索引

| 文档 | 内容 |
|---|---|
| [hardware/板载资源.md](hardware/板载资源.md) | 主控/存储/接口/按键/分区/已知限制 |
| [hardware/焊接教程.md](hardware/焊接教程.md) | 手工焊接顺序、测试点电压/电阻 |
| [hardware/接口与引脚.md](hardware/接口与引脚.md) | 按键/串口/USB/屏幕/摄像头/音频引脚 |
| [hardware/板卡照片/](hardware/板卡照片/) | 实物照片 |
| [docs/01-quick-start.md](docs/01-quick-start.md) | 上电、连接、第一次使用 |
| [docs/02-flashing.md](docs/02-flashing.md) | 烧 TF 卡、刷 boot、恢复 |
| [docs/03-gui/usage.md](docs/03-gui/usage.md) | GUI 页面/按键/功能详解 |
| [docs/03-gui/keymap.md](docs/03-gui/keymap.md) | 6 键语义与各页面操作 |
| [docs/04-faq.md](docs/04-faq.md) | 常见问题排查 |
| [docs/05-commands.md](docs/05-commands.md) | 板端命令大全（GUI/日志/音频/网络/工具） |
| [releases/README.md](releases/README.md) | 镜像版本与下载 |
| [CHANGELOG.md](CHANGELOG.md) | 版本更新记录 |
| [docs/06-legal/licenses.md](docs/06-legal/licenses.md) | 许可证与第三方组件 |

## 仓库结构

```
V851S_Linux_Board/
├── hardware/            # 板卡文档、焊接说明、照片（设计文件在嘉立创）
├── docs/                # 快速开始、烧录、GUI 使用、命令大全、常见问题
├── software/            # GUI/工具源码（开发者参考，普通用户不需要）
├── releases/            # 镜像下载说明（镜像放 GitHub Releases）
├── scripts/             # 可选的烧卡脚本
├── CHANGELOG.md
└── LICENSE
```

> SDK 编译、维护者发布流程等开发文档暂不随公开仓库提供；普通用户只需烧录 Release 镜像。

## 硬件开源

原理图、PCB、BOM、Gerber、装配图已发布到嘉立创开源硬件平台：  
**链接：<https://oshwhub.com/eda_xmaobrkph/project_xxfjurcx>**  
说明见 [hardware/README.md](hardware/README.md)。

## 版本

- 当前固件：**v0.17.4**（镜像 md5 `1253f5b78e133d0c8f2af685cc1b8519`，2026-11-30）
- Release 附件待上传；下载/校验见 [releases/README.md](releases/README.md)

## 许可证

- 软件代码：MIT（见 [LICENSE](LICENSE)）
- 文档/照片：CC BY-SA 4.0（见 [docs/06-legal/licenses.md](docs/06-legal/licenses.md)）
- 硬件设计：以嘉立创工程页面标注的许可证为准
- 第三方组件：见 [docs/06-legal/third-party.md](docs/06-legal/third-party.md)

> 本项目是个人 DIY 项目，按“现状”提供，不提供任何明示或暗示担保；上电/焊接/刷机有风险，请自行评估。
