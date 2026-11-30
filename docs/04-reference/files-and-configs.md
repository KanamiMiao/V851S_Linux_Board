# 文件与配置

## 1. 系统分区

见 [分区说明](../02-build/partitions.md)。

## 2. GUI 文件

| 路径 | 说明 |
|---|---|
| `/usr/share/v851s_ui` | 出厂 GUI |
| `/mnt/UDISK/gui/current` | 当前 GUI（热更新目标） |
| `/mnt/UDISK/gui/previous` | 上一版（失败回落） |
| `/mnt/UDISK/gui/disable` | 存在则启动器直接进命令行 |
| `/mnt/UDISK/gui/fail_count` | 连续失败计数（3 次回命令行） |
| `/usr/bin/gui` | GUI 启动器 |
| `/etc/init.d/S99gui` | 开机自启服务 |
| `/etc/init.d/S97dropbear-wd` | SSH 看门狗 |

## 3. 配置

| 路径 | 内容 |
|---|---|
| `/mnt/UDISK/ui.cfg` | GUI 配置（分辨率/字体/音量/阅读主题等，JSON） |
| `/mnt/UDISK/boot.flags` | 开机行为 `camera=auto/on/off`、`wifi=...`、`spk=...`、`spk_vol=...` |
| `/tmp/v851s_vo.conf` | 预览进程配置（capture/display 尺寸、layer） |
| `/tmp/preview_rec_path` | 下一段录像输出路径 |
| `/tmp/preview_rec_scale` | 录像画质档（1/2/3） |
| `/tmp/preview_rec.done` | 录像收尾完成标记 |
| `/tmp/preview_snap.jpg` + `.ok` | 快照临时文件 |

## 4. 用户数据

| 路径 | 内容 |
|---|---|
| `/mnt/UDISK/DCIM` | 照片 `photo-*.jpg`、录像 `rec-*.avi` |
| `/mnt/UDISK/.thumb_cache` | 相册缩略图缓存 |
| `/mnt/UDISK/fonts` | 可选字体 |
| `/mnt/UDISK/.novel_pos.json` | 阅读进度 |
| `/mnt/UDISK/.music_lib.json` | 音乐元数据缓存（时长/ID3） |
| `/mnt/UDISK/books`、`/mnt/UDISK/Music` | 用户内容（自行放置） |
| `/mnt/UDISK/overlay` | rootfs overlay 可写层 |

## 5. 日志

| 路径 | 内容 |
|---|---|
| `/mnt/UDISK/v851s_ui.log` | GUI 日志（按键/Toast/录像计时/自检） |
| `/mnt/UDISK/gui_err.log` | GUI 绘制/线程异常堆栈 |
| `/tmp/v851s_vo.log` | 预览进程日志 |
| `/tmp/dropbear-wd.log` | SSH 看门狗日志 |
| `dmesg` | 内核/驱动/OOM |

## 6. 备份建议

- 刷机前备份 `ui.cfg`、`DCIM`、`fonts`、`books`、`Music`；
- 不要备份 `gui/disable`、`fail_count`（会带回故障状态）；
- 不要把 SSH host key/WiFi 密码提交到公开仓库。
