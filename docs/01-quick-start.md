# 快速开始

## 1. 你需要什么

- 一块焊好的 V851S Linux Board（或成品板）；
- TF 卡（建议 ≥4GB，质量可靠）；
- 5V 电源/Type-C 线；
- 可选：USB-TTL 串口模块（调试）、网线、USB 键盘。

## 2. 获取镜像

从 GitHub Releases 下载（**不要**从 Git 历史里找 img）：

- 文件名：`v851s_linux_lizard_uart0_v<版本>.img.zst`（或 `.img`）
- 校验：对照 Release 里的 `.md5` / `.sha256`
- 当前示例版本：v0.17.4，md5 `1253f5b78e133d0c8f2af685cc1b8519`

详细烧录方法见 [docs/02-build/flashing.md](02-build/flashing.md)。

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

默认 root 密码策略：镜像默认 root **无密码/空密码**（方便调试）。接入不可信网络前请设置密码：

```sh
passwd root
```

> 如果 SSH 连不上：先看串口日志；GUI/网络异常时可用串口登录处理。SSH 由独立看门狗 `S97dropbear-wd` 守护。

## 5. 启动/使用 GUI

板上常用命令：

```sh
gui                 # 正常启动 GUI
gui --version       # 查看版本与选中的目录
gui --console       # 直接进命令行（fbterm）
gui --force-factory # 忽略 UDISK 版本，用出厂版
/etc/init.d/S99gui restart   # 重启 GUI 服务
```

按键：6 个（back/ok/up/down/left/right），也可插 USB 键盘。详细操作见 [docs/03-gui/usage.md](03-gui/usage.md)。

## 6. 更新 GUI（不用重刷镜像）

GUI 支持 UDISK 热更新：

```sh
# PC 上（示例，IP 按你的网络改）
BOARD=root@192.168.1.88 ./scripts/deploy-gui.sh
```

或手动：

```sh
scp -r software/v851s_ui/* root@192.168.1.88:/mnt/UDISK/gui/current/
ssh root@192.168.1.88 '/etc/init.d/S99gui restart'
```

失败保护：启动器会回落到 `previous`/出厂版；连续失败 3 次自动进命令行，检查 `/mnt/UDISK/gui/disable`、`fail_count` 和日志。

## 7. 常见问题

| 现象 | 先做什么 |
|---|---|
| 黑屏/不启动 | 串口看日志；确认 TF 卡镜像；重新烧卡 |
| GUI 起不来 | 查 `/mnt/UDISK/v851s_ui.log` 和 `gui_err.log`；`rm gui/disable gui/fail_count` 后重启 |
| 连不上 SSH | 串口登录；等待 20s（看门狗会拉起 dropbear）；检查 WiFi/网口 IP |
| 相机预览不出帧 | 系统页“重起预览”；查 `/tmp/v851s_vo.log`；必要时重启 |
| 内存不足/OOM | 降低预览分辨率/画质；关闭不用的后台；查 sys 页内存 |
| 录不到声音 | 系统页试录；检查咪头/`arecord`；查看 S99gui 咪头工作点设置 |
