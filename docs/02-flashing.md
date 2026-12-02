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

## 2. 恢复/救砖

- 串口无输出：检查 TF 卡镜像、供电、卡座，重新烧卡；
- 刷错 boot 导致不启动：重新烧录完整镜像最稳；
- GUI 起不来：串口登录后清 `/mnt/UDISK/gui/disable`、`fail_count`，或删除 `/mnt/UDISK/gui/current` 使用出厂版；
- 串口能进 U-Boot：可用全志官方工具恢复。

## 3. 高级：只更新 boot.img（不推荐普通用户）

已能 SSH/串口登录时，可只写 `mmcblk0p3`：

```sh
# 1) 备份原 boot
dd if=/dev/mmcblk0p3 of=/mnt/UDISK/boot_backup.img bs=1M

# 2) 上传新 boot.img 到 /tmp/boot_new.img 后写入
dd if=/tmp/boot_new.img of=/dev/mmcblk0p3 bs=1M conv=fsync
sync
reboot
```

> 操作前确认 boot.img 对应本板；写错分区会导致无法启动。

## 4. 全志官方工具

如果使用 PhoenixCard/PhoenixSuit 等工具，按工具说明选择固件；本仓库验证过的是 `dd` 写卡方式。

## 5. 返回

- [快速开始](01-quick-start.md)
- [GUI 使用详解](03-gui/usage.md)
- [板端命令大全](04-commands.md)
