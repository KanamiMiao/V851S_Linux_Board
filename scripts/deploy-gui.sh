#!/bin/sh
# 把当前 GUI 热更新到板子 UDISK（不刷机）。用法：
#   BOARD=root@192.168.1.88 ./scripts/deploy-gui.sh
set -eu
BOARD=${BOARD:-root@192.168.1.88}
DEST=${DEST:-/mnt/UDISK/gui/current}
HERE=$(cd "$(dirname "$0")/.." && pwd)
SSH=${SSH:-"ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"}
SCP=${SCP:-"scp -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"}

echo "==> 检查连接 $BOARD"
$SSH "$BOARD" 'echo ok' >/dev/null
echo "==> 上传 GUI"
$SSH "$BOARD" "mkdir -p '$DEST'"
$SCP -r "$HERE/software/v851s_ui/." "$BOARD:$DEST/"
$SSH "$BOARD" "cd '$DEST' && python3 -m py_compile main.py ui/*.py || true"
echo "==> 重启 GUI"
$SSH "$BOARD" '/etc/init.d/S99gui restart'
echo "完成。若失败：串口登录后检查 $DEST 与 /mnt/UDISK/v851s_ui.log"
