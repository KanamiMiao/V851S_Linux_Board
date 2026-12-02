# 快速开始（含烧录）

面向第一次使用板子的人：从镜像下载到开机使用。

## 1. 你需要什么

- 一块焊好的 V851S Linux Board（或成品板）；
- TF 卡（建议 ≥4GB，质量可靠；**卡内数据会被清空**）；
- 5V 电源/Type-C 线；
- 可选：USB-TTL 串口模块（调试）、网线、USB 键盘；
- 一台能写 TF 卡的电脑。

## 2. 下载镜像

从 GitHub Releases 下载：

<https://github.com/KanamiMiao/V851S_Linux_Board/releases>

- 文件名类似 `v851s_linux_lizard_uart0_v<版本>.img`（或 `.img.zst`）；
- 对照 Release 里的 `.md5` / `.sha256` 校验；
- 当前版本：**v0.17.5**，md5 `4e2c776eafed477ae089b6bfde658ef0`。

校验（Linux）：

```sh
md5sum v851s_linux_lizard_uart0_v0.17.5.img
# 与 Release 的 .md5 对比
```

如果 Release 暂时没有附件，请先联系作者。普通用户不需要自己编译 SDK。

## 3. 烧录 TF 卡

> ⚠️ 写盘有风险：`/dev/sdX` 选错会清空电脑硬盘。执行前**三次确认**目标设备。

### Linux（dd）

```sh
lsblk -o NAME,SIZE,MODEL,TRAN
# 例：/dev/sdb 是读卡器，确认不是系统盘

# ⚠️ 换成你的卡设备，不要写分区号（不要写 /dev/sdb1）
sudo dd if=v851s_linux_lizard_uart0_v0.17.5.img of=/dev/sdX bs=4M conv=fsync status=progress
sync
# 把 /dev/sdX 换成你的卡设备
```

### Windows / macOS

用 **balenaEtcher** 或 **Rufus**（Windows）选择镜像写入 TF 卡即可。

写完拔出卡，插回板子。

## 4. 上电

1. TF 卡插入板子卡槽；
2. 接屏幕，串口可选；
3. 上电：屏幕出现 GUI 即正常（状态灯是否闪取决于 PD21 接线/是否被以太网复用）。

## 5. 连接板子

| 方式 | 地址 | 说明 |
|---|---|---|
| USB WiFi | `192.168.1.88` | `ssh root@192.168.1.88` |
| 100M 网口 | `192.168.2.88` | 接路由器/局域网后使用 |
| 调试串口 | UART0，115200 8N1 | 无网络时的救援通道 |

默认 root **空密码**，首次登录后建议修改：

```sh
passwd root
```

### ADB（有线/无线）

电脑先安装 **adb（Android platform-tools）**。

**有线 ADB：**

1. USB 模式开关拨到 **ADB / 下侧**（Type-C）；
2. 用**能传数据**的 Type-C 线接电脑（不是只能充电的线）；
3. 电脑执行：

   ```sh
   adb devices
   adb shell
   ```

4. 如果电脑识别不到：把 Type-C 插头翻一面再试；仍不行时看板端 `usbmode status` 和 `/mnt/UDISK/adbd.log`。

**无线 ADB（HUB/上侧，WiFi 可用）：**

v0.17.5 起默认开启：HUB 模式下 `adbd` 会监听 `0.0.0.0:5555`，占用内存约 **580KB**。  
板子和电脑在同一个局域网（USB WiFi 用 `192.168.1.88`，网口用 `192.168.2.88`）：

```sh
adb connect 192.168.1.88:5555
# 或： adb connect 192.168.2.88:5555
adb devices
adb shell
```

如果 `adb devices` 显示 `offline`：多数是电脑端 adb 太旧。Ubuntu 自带的 adb 1.0.39 实测会 offline；换成最新的 Android platform-tools（1.0.41+）即可。

如果提示连接被拒绝：先用 USB ADB 连上，执行：

```sh
adb tcpip 5555
```

再执行上面的 `adb connect`。

> 无线 ADB 提供的是 root shell（和 SSH 等价），请只在可信局域网使用；不需要时可以在比赛/公网环境关闭。

> 注意：USB 开关拨到 ADB（下侧）时，USB HUB/USB WiFi 不工作，无线 ADB 请走网口；拨到 HUB（上侧）时 USB WiFi 可用。切换模式后 adbd 可能被重启，重新 `adb connect` 即可。

> SSH 连不上时：先接串口看启动日志；SSH 有独立看门狗，若长时间不恢复可重启板子再试。

## 6. 启动/使用 GUI

开机自动启动 GUI；也可以手动：

```sh
gui                 # 启动 GUI
gui --version       # 查看版本/选中目录
gui --console       # 进命令行（exit 回 GUI）
```

板上有 6 个按键：**ok / back / up / down / left / right**，也可插 USB 键盘。  
按键用法和每个页面的操作见 [GUI 使用详解](03-gui/usage.md)；日志/音频/网络等命令见 [板端命令大全](04-commands.md)。

## 7. 更新/恢复

- **更新系统**：重新下载 Release 镜像，按上面步骤重新烧卡；
- **恢复出厂**：重新烧录完整镜像最稳；
- GUI 起不来时：串口登录后清 `/mnt/UDISK/gui/disable`、`fail_count`，或删除 `/mnt/UDISK/gui/current` 使用出厂版；
- 刷机前备份 `/mnt/UDISK/DCIM`、`Music`、`books` 和 `ui.cfg`（刷整卡会清空 UDISK）。

## 8. 遇到问题

提供以下信息给作者：

- 串口启动日志；
- `/mnt/UDISK/v851s_ui.log`、`/mnt/UDISK/gui_err.log`；
- 板子版本：`cat /mnt/UDISK/gui/current/VERSION`。

## 9. 其他文档

- [GUI 使用详解](03-gui/usage.md)
- [板端命令大全](04-commands.md)
- [板载资源](../hardware/板载资源.md)
- [焊接教程](../hardware/焊接教程.docx)
