# 软件架构

## 1. 总览

```
┌──────────────────────────────┐
│ /usr/bin/gui（启动器 shell）  │
│  - 选版本 current/previous/factory
│  - 失败计数/命令行往返
└──────────────┬───────────────┘
               │ exec
┌──────────────▼───────────────┐
│ python3 main.py              │
│  - App: 页面栈/按键/脏矩形刷新│
│  - Screen: 直接写 /dev/fb0    │
│  - Pages: 主页/相机/相册/...  │
└───┬───────────────┬──────────┘
    │               │ 子进程/信号
    │               ├─ sample_virvi2vo_snap（预览/SIGUSR1 拍照/SIGUSR2 录像）
    │               ├─ arecord/aplay/amixer
    │               ├─ wpa_cli/iw
    │               └─ imgthumb/imgview/mjpegplay_ctrl
    └─ 文件：/mnt/UDISK（配置/媒体/日志）
```

GUI 是**纯 Python 3 + 标准库**，没有 Qt/GTK；显示层 `ui/screen.py` 把 480×800 BGRA 画到 `/dev/fb0`（mmap 或 pwrite）。
按键输入 `ui/keys.py`：sysfs GPIO 电平轮询（板子 edge 中断不可用）+ evdev（USB 键盘）+ stdin（调试）。

## 2. 渲染框架

- `App`：页面栈、按键分发（normal → menu → modal）、脏矩形局部刷新、Toast/状态栏/提示栏缓存；
- `Page` 子类实现 `draw/hints/key/tick/enter/leave`；
- `Screen`：`rect/fill/punch/blit`；相机预览时把预览矩形 `punch` 成全透明洞，露出 MPP VO 硬件层；
- 字体：内置点阵（`cjk16/cjk24`）或 FreeType 真字体（`fontft.py`，失败自动回退）；
- 性能：整帧约 100–150ms，能局部刷新时只 blit 脏区。

## 3. 相机/预览/录像/拍照

**预览进程**：`sample_virvi2vo_snap`（基于 eyesee-mpp `sample_virvi2vo` 定制）
- VI 取帧 → 手动 `AW_MPI_VO_SendFrame` 显示（原 SYS_Bind tunnel 方式拿不到帧回调）；
- `SIGUSR1` → 当前帧编码 JPEG 到 `/tmp/preview_snap.jpg`（GUI 轮询 `.ok`）；
- `SIGUSR2` → 开始/停止录像：
  - 硬件 MJPEG（VENC）编码 → 逐帧写 AVI；
  - 同时 GUI 用 `arecord` 录麦到 `.aud`；
  - 停止后 GUI 调 `ui/avimerge.py` 把 PCM 音轨合并进 AVI（单文件），删除 `.aud`；
  - 硬件初始化/编码失败自动回退软件 libjpeg worker。

**拍照**：≤50 万像素走硬件 JPEG（VENC 单帧），约 54–58ms；720×1088 单帧驱动超时 → 软件回退，内存不足自动降档（优先 480×854）。

**录像分辨率**：跟随当前预览采集分辨率（硬件编码器不支持缩放；传小尺寸会裁左上角——v0.17.1 修复）；画质档控制码率。

## 4. 音频

- 录音：`arecord` 16kHz 单声道 S16_LE；
- 放音：`aplay`；音量/开关：`amixer`（DAC volume、LINEOUT、SPK）；
- 咪头工作点：`S99gui ensure_mic()` 开机设置（MIC1 on/差分/gain 26）。

## 5. 相册

- `imgthumb` 生成 104×104 BGRA 缩略图（JPEG DCT 缩放），缓存到 `/mnt/UDISK/.thumb_cache`；
- 生成线程常驻，翻页追加任务；缓存校验大小/Alpha，坏缓存自动重建；
- 照片 `imgview`（按显示尺寸 DCT 解码）；视频 `mjpegplay_ctrl`（stdin 控制 pause/seek，底部进度条）；
- 删除：长按 ok（650ms）→ 确认 ModalBox → 删文件 + `.aud` + 缩略图缓存 → 重新扫描。

## 6. 网络/系统

- WiFi：`wpa_cli`（扫描/连接/psk/WPS）；加密新网络弹屏上密码键盘；
- 有线：`/sys`、ioctl、`/proc/net/*`；
- 系统页：版本/内存/存储/温度/出帧率；维护动作；`boot.flags` 三态开关；
- 稳定性：dropbear 独立看门狗（查 22 端口，5s）、日志轮转、内存看门狗。

## 7. 源码模块（software/v851s_ui/ui）

| 模块 | 作用 |
|---|---|
| `app.py` | 应用框架/页面栈/刷新/弹窗 |
| `pages.py` | 相机/相册/设置/系统/网络等页面 |
| `pages_novel.py` | 小说列表/阅读/目录 |
| `preview.py` | 预览进程管理、conf 生成、看门狗 |
| `avimerge.py` | AVI + WAV 合并/抽取音轨 |
| `screen.py`/`draw.py` | 显示与绘制原语 |
| `keys.py` | GPIO/evdev/stdin 按键 |
| `fontft.py` | FreeType 字体 |
| `widgets.py` | 状态栏/提示栏/列表/弹窗/Toast |
| `thumbprefetch.py` | 空闲预生成缩略图 |
| `wifi.py`/`audio.py`/`bootflags.py` | 网络/音频/开机开关 |
| `mpputil.py` | VIN 帧计数/复位/清残留 |

## 8. 已知限制

- 54MB 内存，OOM 是主要风险；
- VIN 独占：预览/录像/拍照不能同时起第二路；
- 硬件 JPEG 单帧不支持高分辨率（≥720p 回退软件）；
- 屏幕背光范围窄；
- 无触摸，全部按键操作。
