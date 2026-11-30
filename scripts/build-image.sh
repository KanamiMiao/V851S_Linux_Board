#!/bin/sh
# 构建并打包整机镜像。用法：SDK_DIR=/path/to/tina-v853-open ./scripts/build-image.sh
set -eu
SDK_DIR=${SDK_DIR:-$HOME/tina-v853-open}
IMG="$SDK_DIR/out/v851s/lizard/openwrt/v851s_linux_lizard_uart0.img"
cd "$SDK_DIR"
echo "==> SDK: $SDK_DIR"
./build.sh openwrt_rootfs
./build.sh pack
echo "==> 镜像: $IMG"
ls -l "$IMG"
md5sum "$IMG" | tee "$IMG.md5"
