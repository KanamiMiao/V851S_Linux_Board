# 快速开始（PhoenixCard 启动卡烧录）

面向第一次使用板子的人：从下载镜像到用 **PhoenixCard 启动卡模式** 烧录、上电、连接板子。  
本文只写已经验证过的 **Windows + PhoenixCard 启动卡模式**；不熟悉其他烧录工具时，不要混用 dd / Etcher / Rufus。

## 1. 你需要什么

- 一块焊好的 V851S Linux Board（或成品板）；
- TF 卡：建议 **8GB–32GB**，质量可靠（**卡内数据会被清空，先备份**）；32GB 卡实测正常；
- TF 卡读卡器；
- Windows 电脑；
- **PhoenixCard**（全志启动卡烧录工具）；
- 5V 电源 / Type-C 数据线；
- 可选：屏幕、USB-TTL 串口模块、USB 键盘、网线。

> 烧录会格式化 TF 卡，卡里的照片、音乐、小说等请先拷出来。

## 2. 下载镜像与校验

镜像在仓库根目录，和 README 同级：

- [`v851s_linux_lizard_uart0.img`](../v851s_linux_lizard_uart0.img)（52MB）
- 当前版本：**v0.17.5**（2026-12-07 重新打包，USB OTG 修复）
- md5：`6685c0ec512207fc4fd8806d55b2e063`

Windows 校验：

```bat
certutil -hashfile .\v851s_linux_lizard_uart0.img MD5
```

输出应为：

```text
6685c0ec512207fc4fd8806d55b2e063
```

Linux 校验：

```sh
md5sum v851s_linux_lizard_uart0.img
```

> 如果 GitHub 网页下载大文件失败，可以 `git clone` 仓库后直接用根目录的 img。  
> 普通用户不需要自己编译 SDK。

## 3. 用 PhoenixCard 启动卡模式烧录

### 3.1 准备

1. 把 TF 卡插入读卡器，再插到 Windows 电脑；
2. 把镜像放到**英文路径**下，例如：

   ```text
   D:\V851S\v851s_linux_lizard_uart0.img
   ```

   路径里有中文或空格时，PhoenixCard 有时会选不到文件或烧录失败。
3. 关闭资源管理器、杀毒软件等可能占用 TF 卡的程序。

### 3.2 PhoenixCard 设置

1. 右键 PhoenixCard，选择 **以管理员身份运行**；
2. 烧录模式必须选 **启动卡（Startup Card）**，**不要选“量产卡”**；
3. 点选择固件 / 镜像，选中 `v851s_linux_lizard_uart0.img`；
4. 先执行 **格式化**（PhoenixCard 自带的格式化；不要用 Windows 资源管理器格式化）；
5. 点 **烧录**，等待进度条完成，不要中途拔卡或关软件。

### 3.3 烧完以后

1. 等待提示“烧录完成”；
2. 在 Windows 里**安全弹出** TF 卡；
3. 如果 Windows 弹出“需要格式化此卡”的提示，**点取消，不要格式化**——这是 Allwinner 启动卡格式，Windows 不识别是正常的；
4. 把 TF 卡插回板子卡槽。

### 常见烧录失败

- 选不到镜像：换英文路径，确认文件是完整 52MB；
- 烧录到一半失败：换读卡器/USB 口，重新打开 PhoenixCard；
- 误选了“量产卡”：重新选“启动卡”，格式化后再烧；
- 烧完板子不启动：确认卡插到位、卡是启动卡模式，必要时重新烧录。

## 4. 第一次上电

1. TF 卡插入板子；
2. 接屏幕，串口可选；
3. 上电（5V / Type-C）；
4. 等待首次启动，屏幕出现 GUI 即正常；状态灯是否闪取决于 PD21 接线/是否被以太网复用。

第一次启动注意：

- **有线 ADB 可能先显示 `offline`**：等待系统启动完成后，**断电重启一次**；重启后一般变 `device`；
- **UDISK 会自动扩展到整张卡**：32GB 卡首次启动后 `/mnt/UDISK` 约 29GB，不需要手动扩分区；
- 首次启动会比平时慢一些，等 GUI 和网络起来再操作。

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

### 有线 ADB

1. 把 USB 模式开关 PD19 拨到 **ADB / device 侧**（下侧）；
2. 用**能传数据**的 Type-C 线接电脑（不是只能充电的线）；
3. 第一次启动如果显示 `offline`，**重启板子一次**；
4. 电脑执行：

   ```sh
   adb devices
   adb shell
   ```

   正常应看到：

   ```text
   20080411    device
   ```

5. 如果还是识别不到：

   - Type-C 插头翻一面再试；
   - 换一根能传数据的线、换电脑 USB 口；
   - 板端查看：

     ```sh
     usbmode status
     cat /sys/class/udc/4100000.udc-controller/state
     cat /mnt/UDISK/adbd.log
     ```

   正常状态应该是 `usb_device`、`configured`。

> 如果只有 Type-C 某一面能 ADB：软件上已经切到 device/Type-C，另一面不识别通常是 Type-C 座子/CC 或数据线问题，不是 adb 配置问题。

### 无线 ADB（WiFi/网口可用时）

板子和电脑在同一个局域网（USB WiFi 用 `192.168.1.88`，网口用 `192.168.2.88`）：

```sh
adb connect 192.168.1.88:5555
# 或： adb connect 192.168.2.88:5555
adb devices
adb shell
```

说明：

- 需要电脑安装较新的 Android platform-tools；
- 如果 `adb devices` 显示 `offline`，先重启板子，再重试；
- 如果提示连接被拒绝：先用有线 ADB 连上，执行 `adb tcpip 5555`，再 `adb connect`；
- 无线 ADB 提供的是 root shell（和 SSH 等价），请只在可信局域网使用。

> USB 开关拨到 ADB（下侧）时 USB HUB/USB WiFi 不工作；拨到 HUB（上侧）时 USB WiFi 可用。切换模式后 adbd 可能被重启，重新连接即可。

## 6. 启动/使用 GUI

开机自动启动 GUI；也可以手动：

```sh
gui                 # 启动 GUI
gui --version       # 查看版本/选中目录
gui --console       # 进命令行（exit 回 GUI）
```

板上有 6 个按键：**ok / back / up / down / left / right**，也可插 USB 键盘。  
按键用法和每个页面的操作见 [GUI 使用详解](02-gui.md)；日志/音频/网络等命令见 [板端命令大全](03-commands.md)。

## 7. 更新/恢复

- **更新系统**：重新下载仓库根目录的新镜像，按本文第 3 节用 PhoenixCard **启动卡模式** 重新烧录；
- **恢复出厂**：重新烧录完整镜像最稳；
- GUI 起不来时：串口登录后清 `/mnt/UDISK/gui/disable`、`fail_count`，或删除 `/mnt/UDISK/gui/current` 使用出厂版；
- 重刷前备份 `/mnt/UDISK/DCIM`、`/mnt/UDISK/music`、`/mnt/UDISK/books` 和 `ui.cfg`（**格式化 TF 卡会清空 UDISK**）。

> 重刷后 UDISK 上如果留有旧 overlay，首次启动可能出现短暂的 SSH/ADB 异常；重启一次即可。重启后仍异常，再查串口日志和 `/mnt/UDISK/v851s_ui.log`。

## 8. 遇到问题

提供以下信息给作者：

- PhoenixCard 烧录日志/结果；
- 卡容量和烧录步骤（启动卡/量产卡、是否格式化）；
- 串口启动日志；
- `/mnt/UDISK/v851s_ui.log`、`/mnt/UDISK/gui_err.log`；
- 板子版本：`cat /mnt/UDISK/gui/current/VERSION` 或 `cat /usr/share/v851s_ui/VERSION`。

## 9. 其他文档

- [GUI 使用详解](02-gui.md)
- [板端命令大全](03-commands.md)
- [板载资源](../hardware/板载资源.md)
- [焊接教程](../hardware/焊接教程.docx)
