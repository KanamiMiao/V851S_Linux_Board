# 快速开始

## 1. 你需要什么

- 一块焊好的 V851S Linux Board（或成品板）；
- TF 卡（建议 ≥4GB，质量可靠）；
- 5V 电源/Type-C 线；
- 可选：USB-TTL 串口模块（调试）、网线、USB 键盘。

## 2. 获取镜像

从 GitHub Releases 下载（页面：[releases](https://github.com/KanamiMiao/V851S_Linux_Board/releases)）：

- 文件名：`v851s_linux_lizard_uart0_v<版本>.img`（或 `.img.zst`）
- 校验：对照 Release 里的 `.md5` / `.sha256`
- 当前版本：v0.17.4，md5 `1253f5b78e133d0c8f2af685cc1b8519`

如果 Release 暂时没有附件，请先联系作者；普通用户不需要自己编译 SDK。

详细烧录方法见 [烧录说明](02-flashing.md)。

## 3. 上电

1. 烧好卡插入 TF 槽；
2. 接串口（可选）和屏幕；
3. 上电：状态灯闪 3 下表示系统启动；屏幕出现 GUI 即正常。

## 4. 连接开发板

| 方式 | 地址 | 备注 |
|---|---|---|
| USB WiFi | `192.168.1.88` | `ssh root@192.168.1.88` |
| 网口 | `192.168.2.88` | 接路由器/局域网后使用 |
| 调试串口 | UART0，115200 8N1 | 无网络时的救援通道 |

默认 root 密码：**空密码**（方便首次调试）。接入不可信网络前请设置密码：

```sh
passwd root
```

> 如果 SSH 连不上：先看串口日志；SSH 由独立看门狗守护，通常等待十几秒会恢复。

## 5. 启动/使用 GUI

板上常用命令：

```sh
gui                 # 正常启动 GUI（开机也会自动启动）
gui --version       # 查看版本与选中的目录
gui --console       # 进命令行（fbterm；exit 后回 GUI）
```

按键：6 个（back/ok/up/down/left/right），也可插 USB 键盘。详细操作见 [GUI 使用详解](03-gui/usage.md)，常用板端命令见 [命令大全](05-commands.md)。

## 6. 更新系统

普通用户：**重新烧录 Release 镜像**即可。  
GUI 热更新/Patch 属于开发者操作，不在本用户文档范围；如确实需要，请先备份 UDISK 数据并联系作者。

## 7. 遇到问题

先看 [常见问题](04-faq.md)；无法解决时提供：

- 串口启动日志；
- `/mnt/UDISK/v851s_ui.log`、`/mnt/UDISK/gui_err.log`；
- 板子版本（`cat /mnt/UDISK/gui/current/VERSION`）。
