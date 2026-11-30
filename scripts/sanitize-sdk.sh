#!/bin/sh
# 发布前清理 SDK overlay 中的真实 WiFi 凭据/SSH host key。
# 会覆盖 etc/wpa_supplicant.conf（请先备份！）
set -eu
SDK_DIR=${SDK_DIR:-$HOME/tina-v853-open}
BASE="$SDK_DIR/openwrt/target/v851s/v851s-lizard/busybox-init-base-files"
CONF="$BASE/etc/wpa_supplicant.conf"
[ -d "$BASE" ] || { echo "找不到 overlay: $BASE"; exit 1; }

echo "==> 检查现有凭据"
grep -nE 'ssid=|psk=' "$CONF" 2>/dev/null || true

echo "==> 写入无凭据模板: $CONF"
cat > "$CONF" <<'EOF'
ctrl_interface=/var/run/wpa_supplicant
update_config=1
# 发布镜像默认不包含 WiFi 凭据；请通过 GUI 网络页或 wpa_cli 连接
EOF

echo "==> 移除 SSH host key（首次启动自动生成）"
find "$BASE/etc/dropbear" -maxdepth 1 -type f \( -name '*host_key*' -o -name '*.key' \) -print -delete 2>/dev/null || true

echo "==> 检查残留"
grep -rInaE 'ssid=|psk=' "$BASE/etc" 2>/dev/null | head || true
echo "完成。请重新打包镜像，并做一次无凭据启动验证。"
