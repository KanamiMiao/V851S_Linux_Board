# 烧录与刷机

> ⚠️ 写盘/刷机有风险，选错设备会清空电脑硬盘。所有 `dd` 命令执行前**三次确认**目标设备。

## 1. 烧 TF 卡（最常用）

1. 下载 Release 镜像并校验：
   ```sh
   md5sum v851s_linux_lizard_uart0_v0.17.4.img
   # 对照 Release 里的 .md5
   ```
2. 找到 TF 卡设备（Linux）：
   ```sh
   lsblk -o NAME,SIZE,MODEL,TRAN
   # 例：/dev/sdb 是读卡器，务必确认不是系统盘
   ```
3. 写卡（⚠️ `/dev/sdX` 换成你的卡，不要写分区号）：
   ```sh
   sudo dd if=v851s_linux_lizard_uart0_v0.17.4.img of=/dev/sdX bs=4M conv=fsync status=progress
   sync
   ```
4. 拔出卡，插回板子，上电。

也可以用 balenaEtcher / Rufus（选择“从镜像写入”）等工具写卡。

## 2. 板内只更新 boot.img（不动 rootfs/UDISK）

已能 SSH 或串口登录时，可只刷 `mmcblk0p3`：

```sh
# 1) 备份原 boot
dd if=/dev/mmcblk0p3 of=/mnt/UDISK/boot_backup.img bs=1M

# 2) 上传新 boot.img 到 /tmp/boot_new.img 后写入
dd if=/tmp/boot_new.img of=/dev/mmcblk0p3 bs=1M conv=fsync
sync
reboot
```

## 3. 板内更新 GUI（不刷机）

见 [快速开始 §6](../01-quick-start.md) 或 `scripts/deploy-gui.sh`。

## 4. 恢复/救砖

- 串口能进 U-Boot：可用全志工具/烧录卡恢复；
- 串口无输出：检查 TF 卡镜像、供电、卡座；
- 刷错 boot 导致不启动：重新烧卡最稳；
- GUI 起不来：串口登录后清 `/mnt/UDISK/gui/disable`、`fail_count`，或 `rm -rf /mnt/UDISK/gui/current` 用出厂版。

## 5. 全志工具

如果使用全志官方烧录工具（PhoenixCard/PhoenixSuit 等），按工具说明选择固件；本仓库只保证 `dd` 写卡方式验证过。
