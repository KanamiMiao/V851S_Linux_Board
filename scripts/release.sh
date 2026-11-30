#!/bin/sh
# 生成发布产物与校验文件（不上传）。用法：./scripts/release.sh v0.17.4
set -eu
VER=${1:?用法: $0 <版本号>}
SDK_DIR=${SDK_DIR:-$HOME/tina-v853-open}
IMG="$SDK_DIR/out/v851s/lizard/openwrt/v851s_linux_lizard_uart0.img"
OUT="dist/$VER"
mkdir -p "$OUT"
[ -f "$IMG" ] || { echo "找不到镜像: $IMG"; exit 1; }
cp "$IMG" "$OUT/v851s_linux_lizard_uart0_$VER.img"
( cd "$OUT"
  md5sum "v851s_linux_lizard_uart0_$VER.img" > "v851s_linux_lizard_uart0_$VER.img.md5"
  sha256sum "v851s_linux_lizard_uart0_$VER.img" > "v851s_linux_lizard_uart0_$VER.img.sha256"
  if command -v zstd >/dev/null 2>&1; then
    zstd -19 -T0 "v851s_linux_lizard_uart0_$VER.img" -o "v851s_linux_lizard_uart0_$VER.img.zst"
  fi
)
cat > "$OUT/RELEASE_NOTES.md" <<EOF
# v$VER

## 变更
- TODO: 从 CHANGELOG.md 摘录

## 镜像
- 文件: v851s_linux_lizard_uart0_$VER.img（必要时 .zst）
- md5: $(cat "$OUT"/*.md5 | awk '{print $1}')
- sha256: $(cat "$OUT"/*.sha256 | awk '{print $1}')

## 烧录
见 docs/02-build/flashing.md
EOF
echo "产物在 $OUT"; ls -lh "$OUT"
