# V851S Linux Board · 喵喵派

一块基于全志 **V851S（sun8iw21p1）** 的 DIY Linux 小终端：480×800 MIPI 竖屏、6 个物理按键、摄像头、麦克风/喇叭、100M 网口、USB WiFi/ADB，运行 Tina/Linux + 纯 Python GUI。

> 本仓库面向**使用者**：焊接、烧录、使用板卡。  
> 硬件设计（原理图/PCB/BOM/Gerber/装配图）在嘉立创开源工程：  
> **<https://oshwhub.com/eda_xmaobrkph/project_xxfjurcx>**  
> 固件镜像直接放在仓库根目录（和 README 同级）：[`v851s_linux_lizard_uart0_v0.17.5.img`](v851s_linux_lizard_uart0_v0.17.5.img)

## 特性（固件 v0.17.5）

- 无触摸、6 键（PA6–PA11）+ 可选 USB 键盘；
- 相机：实时预览、拍照（硬件 JPEG 优先）、边预览边录像（硬件 MJPEG + 麦克风声音，单文件 AVI）；
- 相册：缩略图网格、照片查看、视频播放（暂停/±5 秒/长按音量/进度条）、长按删除；
- 小说阅读、音乐播放、网络（有线/WiFi、屏上密码键盘、WPS）、系统信息/维护、设置；
- 480×800 MIPI-DSI 屏；100M 网口（默认 `192.168.2.88`）；USB WiFi（默认 `192.168.1.88`）；HUB 模式默认开启无线 ADB（5555），ADB 模式支持有线 ADB；
- UDISK 数据分区；`gui` 启动器支持失败自愈、命令行往返。

## 快速开始

1. 按 [焊接教程](hardware/焊接教程.docx) 焊板（成品板可跳过）；
2. 按 [快速开始（含烧录）](docs/01-quick-start.md) 烧录根目录镜像、上电；
3. 串口/SSH 登录后运行 `gui`（开机也会自动启动）；
4. 操作按键见 [GUI 使用详解](docs/02-gui.md)。

默认地址：USB WiFi `192.168.1.88`，网口 `192.168.2.88`。默认 root 空密码，首次登录后请 `passwd root`。

## 文档索引

| 文档 | 内容 |
|---|---|
| [hardware/板载资源.md](hardware/板载资源.md) | 主控/存储/接口/按键/分区/已知限制 |
| [hardware/焊接教程.docx](hardware/焊接教程.docx) | 原版焊接教程（Word，含图片） |
| [hardware/接口与引脚.md](hardware/接口与引脚.md) | 按键/串口/USB/屏幕/摄像头/音频引脚 |
| [docs/01-quick-start.md](docs/01-quick-start.md) | 下载镜像、烧 TF 卡、上电、连接、恢复 |
| [docs/02-gui.md](docs/02-gui.md) | GUI 页面/按键/功能详解 |
| [docs/03-commands.md](docs/03-commands.md) | 板端命令大全（日志/音频/网络/工具） |
| [docs/04-licenses.md](docs/04-licenses.md) | 许可证与第三方组件 |

## 仓库结构

```
V851S_Linux_Board/
├── v851s_linux_lizard_uart0_v0.17.5.img   # 固件镜像（52MB）
├── hardware/            # 板载资源、接口、焊接教程 docx
├── docs/                # 01 快速开始 / 02 GUI / 03 命令 / 04 许可证
├── software/
│   ├── v851s_ui/        # GUI（纯 Python）
│   ├── system/          # gui 启动器、S99gui、看门狗、USB/状态灯脚本
│   ├── tools/imgview/   # imgview / imgthumb / mjpegplay（C 源码）
│   └── mpp/             # 预览/录像 MPP sample 源码与配置
└── LICENSE
```

> SDK 编译、维护者发布流程等开发文档暂不随公开仓库提供；普通用户只需烧录 Release 镜像。

## 硬件开源

原理图、PCB、BOM、Gerber、装配图：  
**<https://oshwhub.com/eda_xmaobrkph/project_xxfjurcx>**  
说明见 [hardware/README.md](hardware/README.md)。

## 版本

- 当前固件：**v0.17.5**（2026-12-02，镜像 md5 `4e2c776eafed477ae089b6bfde658ef0`）
- 镜像：[`v851s_linux_lizard_uart0_v0.17.5.img`](v851s_linux_lizard_uart0_v0.17.5.img)（仓库根目录）

## 许可证

- 软件代码：MIT（见 [LICENSE](LICENSE)）
- 文档/图片：CC BY-SA 4.0（见 [docs/04-licenses.md](docs/04-licenses.md)）
- 硬件设计：以嘉立创工程页面为准
- 第三方组件：见 [docs/04-licenses.md](docs/04-licenses.md)

> 安全提示：无线 ADB 和 SSH 都是 root shell，默认开启；请只在可信局域网使用，公网/比赛环境建议关闭。
>
> 本项目是个人 DIY 项目，按“现状”提供，不提供任何明示或暗示担保；上电/焊接/刷机有风险，请自行评估。
