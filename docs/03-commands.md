# 板端命令大全

> 适用于固件 **v0.17.5**。板子默认 root 空密码；普通用户不需要这些命令也能用 GUI，本文给排障/进阶使用。  
> 注意：板子的 busybox **没有 `command -v`**，判断文件请用 `[ -x /绝对路径 ]`。

## 1. 最常用

```sh
gui                         # 启动 GUI（开机已自动启动，一般不需要手动跑）
gui --version               # 看当前/出厂版本、选中目录
gui --console               # 进命令行（fbterm，exit 回 GUI）
/etc/init.d/S99gui status   # 看 GUI 服务状态（running/pid）
/etc/init.d/S99gui restart  # 重启 GUI
cat /mnt/UDISK/gui/current/VERSION   # 当前 GUI 版本
reboot                      # 重启板子
poweroff                    # 关机（能正常停服务时）
```

## 2. 日志与排障

```sh
tail -f /mnt/UDISK/v851s_ui.log     # GUI 运行日志（按键/Toast/录像）
tail -n 100 /mnt/UDISK/gui_err.log  # GUI 绘制/线程异常
tail -f /tmp/v851s_vo.log           # 预览进程日志
tail -f /tmp/dropbear-wd.log         # SSH 看门狗日志
dmesg | tail -30                    # 内核/驱动/OOM
ps | grep "[m]ain.py"               # GUI 进程
ps | grep "[s]ample_virvi2vo"       # 预览进程
```

## 3. 系统/存储状态

```sh
cat /proc/meminfo | grep -E 'MemAvailable|CmaFree'
free
df -h /
df -h /mnt/UDISK
cat /proc/partitions
cat /proc/uptime
cat /sys/class/thermal/thermal_zone0/temp   # 温度（若有）
```

## 4. GUI 服务/保护

```sh
/etc/init.d/S97dropbear-wd status   # SSH 看门狗（若支持 status）
/etc/init.d/S97dropbear-wd start
rm -f /mnt/UDISK/gui/disable        # 解除“直接进命令行”
rm -f /mnt/UDISK/gui/fail_count     # 清连续失败计数
ls -l /mnt/UDISK/gui/current /mnt/UDISK/gui/previous
```

## 5. 相机/录像/拍照（进阶）

GUI 内部会启动预览进程，并通过信号控制；一般**不需要手工操作**，排障时可参考：

| 操作 | 底层行为 |
|---|---|
| GUI 开预览 | 启动 `/usr/bin/mpp_samples/sample_virvi2vo_snap -path /tmp/v851s_vo.conf` |
| 拍照 | 对预览进程发 `SIGUSR1` → `/tmp/preview_snap.jpg` + `.ok` |
| 开始录像 | 写 `/tmp/preview_rec_path`、`/tmp/preview_rec_scale`，发 `SIGUSR2` |
| 停止录像 | 再发 `SIGUSR2` → `/tmp/preview_rec.done` |
| 音视频合并 | GUI 的 `ui/avimerge.py` 把 `.aud` 合并进 AVI |
| 录像输出 | `/mnt/UDISK/DCIM/rec-NNNN.avi` |

手工拍照示例（先有预览进程）：

```sh
kill -USR1 $(pidof sample_virvi2vo_snap)   # 若 pidof 不可用，用 ps 查 PID
ls -l /tmp/preview_snap.jpg
```

> 直接手发信号可能与 GUI 操作冲突，排障后请重启 GUI。

## 6. 相册/播放工具

```sh
/usr/bin/imgthumb <in.jpg> <out.raw> 104   # 生成 104x104 BGRA 缩略图
/usr/bin/imgview <photo.jpg>               # 全屏看图（会接管显示）
/usr/bin/mjpegplay_ctrl <rec.avi>          # 播放 MJPEG AVI
# 播放中可向 stdin 发送：p 暂停/继续，l 后退，r 前进，q 退出
```

缓存目录：`/mnt/UDISK/.thumb_cache/`；删除缓存后相册会重新生成。

## 7. 音频

```sh
arecord -l                                  # 查看录音设备
aplay -l                                    # 查看播放设备
amixer get 'DAC volume'                     # 查看音量
amixer -q sset 'DAC volume' 70%             # 设置音量
amixer -q sset SPK on                       # 打开喇叭
amixer -q sset MIC1 on                      # 打开咪头
# 试录 3 秒：
arecord -d 3 -f S16_LE -r 16000 -c 1 /tmp/test.wav
aplay -q /tmp/test.wav
```

## 8. ADB（有线/无线）

电脑端（Android platform-tools）：

```sh
adb devices
adb shell
adb connect 192.168.1.88:5555   # WiFi
adb connect 192.168.2.88:5555   # 网口
adb tcpip 5555                  # 先 USB 连接后开启无线 ADB
adb disconnect
```

板端检查：

```sh
usbmode status                  # 看 adbd 进程/5555 监听
ps | grep "[a]dbd"
netstat -ltn 2>/dev/null | grep 5555
```

- USB 开关下侧/Type-C：有线 ADB；上侧/HUB：USB WiFi + USB-A；
- v0.17.5 起 HUB 模式默认开启无线 ADB：`adbd` 监听 5555，约 580KB 内存；`usbmode status` 可确认；
- 如果 `adb devices` 显示 offline，升级电脑端 platform-tools（Ubuntu 自带 1.0.39 实测会 offline）；
- 无线 ADB 的 IP 用板子当前 WiFi 或网口地址；
- 连接失败先确认数据线支持传输，并试翻转 Type-C。

## 9. 网络

```sh
wpa_cli -i wlan0 status
wpa_cli -i wlan0 scan
wpa_cli -i wlan0 scan_results
wpa_cli -i wlan0 disconnect
ping -c 3 192.168.1.1
ip addr           # 或 ifconfig（以镜像实际 busybox 为准）
```

- USB WiFi 默认 `192.168.1.88`；
- 网口默认 `192.168.2.88`；
- GUI 网络页支持屏上密码键盘，一般不需要手敲 `wpa_cli set_network psk`。

## 10. USB 模式 / 状态灯

```sh
usbmode status       # 查看 USB HUB/ADB 模式（板上命令为 /usr/bin/usbmode）
usbmode sync         # 按开关状态同步
usbmode device       # 切到 Type-C/ADB
usbmode host         # 切到 USB-A/HUB
```

状态灯由 GUI 心跳/启动脚本控制；板上命令是 `/usr/bin/statusled`（`statusled status` 查看，`statusled blink 120 3` 闪 3 下）。

## 11. 文件位置速查

| 路径 | 内容 |
|---|---|
| `/mnt/UDISK/DCIM` | 照片/录像 |
| `/mnt/UDISK/gui/current` | 当前 GUI |
| `/mnt/UDISK/gui/previous` | 上一版 GUI |
| `/mnt/UDISK/ui.cfg` | GUI 配置 |
| `/mnt/UDISK/boot.flags` | 开机行为（camera/wifi/spk） |
| `/mnt/UDISK/fonts` | 字体 |
| `/mnt/UDISK/.thumb_cache` | 相册缩略图缓存 |
| `/tmp/v851s_vo.conf` | 预览配置 |
| `/tmp/preview_snap.jpg` | 最近快照 |

## 12. 已实测（v0.17.5）

```sh
gui --version                       # OK
/etc/init.d/S99gui status           # OK：running (pid ...)
cat /mnt/UDISK/gui/current/VERSION  # OK：0.17.4
amixer get 'DAC volume'             # OK
wpa_cli -i wlan0 status             # OK（实际 /usr/sbin/wpa_cli）
cat /proc/partitions                # OK
[ -x /usr/bin/imgthumb ] && echo ok
[ -x /usr/bin/imgview ] && echo ok
[ -x /usr/bin/mjpegplay_ctrl ] && echo ok
```

v0.17.5 无线 ADB 实测：

```text
HUB/上侧 + WiFi:
  adb connect 192.168.1.88:5555  → device
  adb shell                      → OK
  adb push                       → OK
  adbd VmRSS                     → 528–580KB
```

> 电脑端 adb 太旧（例如 Ubuntu 自带 1.0.39）可能显示 offline，升级 platform-tools 后正常。

> 固件升级后个别路径可能变化；本文以 v0.17.5 为准。
