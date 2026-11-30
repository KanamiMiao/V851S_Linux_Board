#!/bin/sh
# 把镜像写到 SD/TF 卡。危险操作：请先确认设备！
# 用法：sudo DEV=/dev/sdX IMG=path/to.img ./scripts/flash-sdcard.sh
set -eu
DEV=${DEV:-}
IMG=${IMG:-}
[ -n "$DEV" ] && [ -n "$IMG" ] || { echo "用法: sudo DEV=/dev/sdX IMG=xxx.img $0"; exit 2; }
[ -b "$DEV" ] || { echo "$DEV 不是块设备"; exit 2; }
[ -f "$IMG" ] || { echo "$IMG 不存在"; exit 2; }
echo "目标设备: $DEV ($(lsblk -no SIZE,MODEL "$DEV" 2>/dev/null | head -1))"
echo "镜像: $IMG ($(du -h "$IMG" | cut -f1))"
echo "⚠️ 这会清空 $DEV 上的所有数据！"
printf "输入 WRITE 继续: "; read -r ans
[ "$ans" = "WRITE" ] || { echo "已取消"; exit 1; }
dd if="$IMG" of="$DEV" bs=4M conv=fsync status=progress
sync
echo "写入完成，请插回板子并上电。"
