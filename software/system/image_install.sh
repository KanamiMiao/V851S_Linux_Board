#!/bin/sh
# 把本仓库的 GUI/系统脚本安装进 Tina SDK 的板级 overlay。
# 用法：SDK_DIR=/path/to/tina-v853-open ./software/system/image_install.sh
set -eu
SDK_DIR=${SDK_DIR:-$HOME/tina-v853-open}
HERE=$(cd "$(dirname "$0")/.." && pwd)          # software/
ROOT=$(cd "$HERE/.." && pwd)                    # repo root
BASE="$SDK_DIR/openwrt/target/v851s/v851s-lizard/busybox-init-base-files"
GUI_SRC="$ROOT/software/v851s_ui"
SYS_SRC="$ROOT/software/system"

[ -d "$BASE" ] || { echo "找不到 SDK overlay: $BASE"; exit 1; }

echo "==> GUI -> $BASE/usr/share/v851s_ui"
rm -rf "$BASE/usr/share/v851s_ui"
mkdir -p "$BASE/usr/share/v851s_ui"
cp -r "$GUI_SRC/." "$BASE/usr/share/v851s_ui/"
rm -rf "$BASE/usr/share/v851s_ui/__pycache__" "$BASE/usr/share/v851s_ui/ui/__pycache__"

echo "==> 启动器/init"
mkdir -p "$BASE/usr/bin" "$BASE/etc/init.d"
cp "$SYS_SRC/gui" "$BASE/usr/bin/gui"
chmod +x "$BASE/usr/bin/gui"
cp "$SYS_SRC/S99gui" "$BASE/etc/init.d/S99gui"
cp "$SYS_SRC/S97dropbear-wd" "$BASE/etc/init.d/S97dropbear-wd"
chmod +x "$BASE/etc/init.d/S99gui" "$BASE/etc/init.d/S97dropbear-wd"
[ -f "$SYS_SRC/usbmode.sh" ] && cp "$SYS_SRC/usbmode.sh" "$BASE/usr/bin/usbmode.sh" && chmod +x "$BASE/usr/bin/usbmode.sh" || true
[ -f "$SYS_SRC/statusled.sh" ] && cp "$SYS_SRC/statusled.sh" "$BASE/usr/bin/statusled.sh" && chmod +x "$BASE/usr/bin/statusled.sh" || true

echo "==> 完成。下一步："
echo "  cd $SDK_DIR && ./build.sh openwrt_rootfs && ./build.sh pack"
echo "注意：mpp sample 与 imgview 工具需单独编译/安装（见 software/mpp、software/tools）。"
