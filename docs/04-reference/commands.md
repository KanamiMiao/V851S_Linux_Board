# GUI 操作 ↔ 实际命令/API/文件对照

GUI 是**纯 Python 进程**（`main.py`），绝大多数操作在进程内完成（直接写 `/dev/fb0`、读文件、调 Python 标准库），不是“每个按钮对应一条 shell 命令”。  
下表列出真正启动外部程序/系统接口的地方，便于排障和脚本化复现。

## 1. 启动/服务

| 操作/入口 | 实际命令/文件 |
|---|---|
| 开机自启 GUI | `/etc/init.d/S99gui start` → `setsid /usr/bin/gui` |
| 手动启动 | `gui` → `python3 main.py --fb /dev/fb0 --preview mpp --keys gpio,evdev` |
| 带命令行 | `gui --console` → `fbterm` |
| 查看版本 | `gui --version` |
| 重启 GUI | `/etc/init.d/S99gui restart`（或系统页“重启界面”） |
| SSH 看门狗 | `/etc/init.d/S97dropbear-wd start`（查 22 端口，5s 一次） |
| 状态灯 | `software/system/statusled.sh`；GUI 内 `ui/statusled.py` 心跳 |
| USB 模式 | `software/system/usbmode.sh`（PD19/PF6） |

## 2. 相机/录像/拍照

| GUI 操作 | 实际进程/信号/文件 |
|---|---|
| 开预览 | `sample_virvi2vo_snap -path /tmp/v851s_vo.conf` |
| 暂停/恢复预览 | SIGTERM/重启进程（`ui/preview.py`） |
| 拍照 | 对预览进程发 `SIGUSR1` → 生成 `/tmp/preview_snap.jpg` + `.ok` |
| 开始录像 | 写 `/tmp/preview_rec_path`、`/tmp/preview_rec_scale`，发 `SIGUSR2` |
| 停止录像 | 再发 `SIGUSR2` → 预览进程写 `/tmp/preview_rec.done` |
| 音视频合并 | Python `ui/avimerge.py`（MOVI/AVI 重写，把 `.aud` PCM 合并进 AVI） |
| 拍照兜底 | `/usr/bin/mpp_samples/sample_takePicture`（H.264 硬拍 JPEG 老路径） |
| 预览配置 | `/tmp/v851s_vo.conf`（capture/display 尺寸） |
| 录像文件 | `/mnt/UDISK/DCIM/rec-NNNN.avi`（单文件含音轨），旧版可能还有 `.aud` |

## 3. 相册/播放

| GUI 操作 | 实际命令 |
|---|---|
| 缩略图 | `/usr/bin/imgthumb <in> <out.raw> 104`（板上存在） |
| 查看照片 | `/usr/bin/imgview <jpg>`（板上存在） |
| 播放视频 | `/usr/bin/mjpegplay_ctrl <avi>`（优先，板上存在），回退 `/usr/bin/mjpegplay` |
| 播放控制 | 向播放器 stdin 写 `p/l/r/q`（暂停/后退/前进/退出） |
| 缩略图缓存 | `/mnt/UDISK/.thumb_cache/*.raw` |
| 清理缓存 | 删除 `.thumb_cache/*`（系统页/设置） |

## 4. 音频

| 功能 | 实际命令 |
|---|---|
| 放音 | `aplay -q <file>` |
| 录音（录像） | `arecord -D hw:0,0 -q -t wav -f S16_LE -r 16000 -c 1 <file>` |
| 音量/开关 | `amixer sset 'DAC volume' N%`、`amixer sset LINEOUT/SPK on/off` |
| 咪头工作点 | 由 `S99gui ensure_mic()` 设置 MIC1/差分/gain |

## 5. 网络

| 功能 | 实际命令 |
|---|---|
| WiFi 状态 | `wpa_cli -i wlan0 status`（实际在 `/usr/sbin/wpa_cli`，PATH 可用） |
| 扫描/结果 | `wpa_cli scan` / `scan_results` |
| 连接开放网络 | `wpa_cli add_network/set_network ssid/enable_network/select_network/save_config` |
| 连接加密网络 | 同上，额外 `set_network <id> psk "***"` |
| WPS | `wpa_cli wps_pbc` |
| 断开 | `wpa_cli disconnect` |
| 有线状态 | `/sys/class/net/eth0/*`、ioctl、`/proc/net/dev`、`/proc/net/route` |
| 网关 ping | `ping`（Python 子进程） |

## 6. 系统/其他

| 功能 | 实际命令/文件 |
|---|---|
| 日志清空 | `: > /mnt/UDISK/v851s_ui.log` |
| 诊断 | `mpputil.vin_nodes()` 读 `/sys/kernel/debug/mpp/vi` 帧计数 |
| 内存看门狗 | `/proc/meminfo`；必要时停预览/清缓存 |
| 音频试录 | `arecord` + 回放 `aplay` |
| 格式化/存储 | TODO（当前系统页“格式化”未实现真实擦除） |

## 7. 板端实测命令（v0.17.4，2026-11-30）

以下命令已在板子上实际执行验证：

```sh
gui --version
/etc/init.d/S99gui status          # 输出 S99gui: running (pid ...)
cat /mnt/UDISK/gui/current/VERSION # 0.17.4 (2026-11-30)
[ -x /usr/bin/imgthumb ] && echo ok
[ -x /usr/bin/imgview ] && echo ok
[ -x /usr/bin/mjpegplay_ctrl ] && echo ok
[ -x /usr/bin/mpp_samples/sample_virvi2vo_snap ] && echo ok
amixer get 'DAC volume'
wpa_cli -i wlan0 status
cat /proc/partitions
```

注意：板子的 busybox **没有 `command -v`**，脚本/文档请用 `[ -x /绝对路径 ]` 或直接执行命令判断。

## 8. 常用手工命令

```sh
gui --version
ps | grep main.py
tail -f /mnt/UDISK/v851s_ui.log
cat /mnt/UDISK/gui/current/VERSION
ls /mnt/UDISK/DCIM
cat /proc/meminfo | grep -E 'MemAvailable|CmaFree'
dmesg | tail -30
```
