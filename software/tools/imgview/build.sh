#!/bin/sh
# 交叉编译相册/播放器工具（需先设置 SDK_DIR）。
# 用法：SDK_DIR=/path/to/tina-v853-open ./software/tools/imgview/build.sh
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SDK_DIR=${SDK_DIR:-$HOME/tina-v853-open}
TC="$SDK_DIR/out/v851s/lizard/openwrt/staging_dir/toolchain/bin/arm-openwrt-linux-muslgnueabi-gcc-8.3.0"
ST="$SDK_DIR/out/v851s/lizard/openwrt/staging_dir/target"
[ -x "$TC" ] || { echo "找不到交叉编译器: $TC"; echo "请设置 SDK_DIR"; exit 1; }

OUT_VIEW=${1:-$HERE/imgview}
OUT_THUMB=${2:-$HERE/imgthumb}
OUT_PLAYER=${3:-$HERE/mjpegplay_ctrl}

STAGING_DIR="$ST" "$TC" -O2 -o "$OUT_VIEW" "$HERE/imgview.c" \
    -I"$ST/usr/include" -I"$ST/usr/include/libpng16" \
    -L"$ST/usr/lib" -ljpeg -lpng16 -lz
STAGING_DIR="$ST" "$TC" -O2 -o "$OUT_THUMB" "$HERE/imgthumb.c" \
    -I"$ST/usr/include" -I"$ST/usr/include/libpng16" \
    -L"$ST/usr/lib" -ljpeg -lpng16 -lz
# 播放器：GUI 使用 mjpegplay_ctrl（stdin 控制暂停/快进），默认输出这个名字
if STAGING_DIR="$ST" "$TC" -O2 -o "$OUT_PLAYER" "$HERE/mjpegplay.c" \
    -I"$ST/usr/include" -I"$ST/usr/include/libpng16" \
    -L"$ST/usr/lib" -ljpeg -lpng16 -lz -lrt 2>/dev/null; then
    :
else
    STAGING_DIR="$ST" "$TC" -O2 -o "$OUT_PLAYER" "$HERE/mjpegplay.c" \
        -I"$ST/usr/include" -L"$ST/usr/lib" -ljpeg
fi
echo "built: $OUT_VIEW $OUT_THUMB $OUT_PLAYER"
