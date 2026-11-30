# 分区与文件系统

> 当前镜像不是普通 MBR/GPT 分区镜像：`fdisk -l v851s_linux_lizard_uart0.img` 看不到分区表，这是全志打包格式，请用对应烧录方式/工具，**不要**手工用 fdisk 编辑镜像。

## 1. 板上实测分区（4GB TF 卡）

| 分区 | 大小 | 用途 |
|---|---|---|
| `mmcblk0p1` | 512KB | boot-res（vfat，挂 `/mnt/extsd`） |
| `mmcblk0p2` | 256KB | 保留 |
| `mmcblk0p3` | 12.6MB | `boot.img`（Android header，可板内更新） |
| `mmcblk0p4` | 61MB | rootfs |
| `mmcblk0p5` | 51MB | 保留/环境 |
| `mmcblk0p6` | 剩余（约 3.7GB） | **UDISK**（ext4，用户数据 + overlay） |

查看命令：

```sh
cat /proc/partitions
mount | grep mmcblk
df -h /mnt/UDISK /
```

## 2. rootfs 与 overlay

- rootfs 以只读方式挂载；
- `/overlay` 位于 UDISK：`/mnt/UDISK/overlay/{upper,workdir}`；
- 因此系统更新/用户修改落在 UDISK；刷 rootfs 不动 UDISK（但刷整卡会清空）。

## 3. UDISK 目录

| 路径 | 内容 |
|---|---|
| `/mnt/UDISK/gui/current` | 当前 GUI（热更新首选） |
| `/mnt/UDISK/gui/previous` | 上一版 GUI（失败回落） |
| `/mnt/UDISK/DCIM` | 照片/录像 |
| `/mnt/UDISK/.thumb_cache` | 相册缩略图缓存 |
| `/mnt/UDISK/fonts` | 可选字体 |
| `/mnt/UDISK/v851s_ui.log` | GUI 日志 |
| `/mnt/UDISK/ui.cfg` | GUI 配置 |
| `/mnt/UDISK/boot.flags` | 开机行为（camera/wifi/spk） |

## 4. 刷机前备份

```sh
# 板上（有 SSH 时）
dd if=/dev/mmcblk0p6 of=/mnt/UDISK/../UDISK_backup.img bs=1M   # 注意容量
# 或 PC 挂载后 tar 整个 UDISK
```

刷完整卡会清空 UDISK，重要数据先备份。
