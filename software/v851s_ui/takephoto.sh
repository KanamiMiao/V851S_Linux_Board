#!/bin/sh
# 一键拍照：MPP sample_takePicture -> JPEG，存 /mnt/UDISK/DCIM/
# 2026-11-28 实测结论（板子 64MB，GUI 在跑）：
#   1280x720 JPEG 编码缓冲会 OOM(rc=137)；640x480 最快最稳。
#   拍照统一 640x480（黑屏时间也最短）。
D=/mnt/UDISK/DCIM
mkdir -p "$D"
avail=$(awk '/MemAvailable/{print int($2)}' /proc/meminfo 2>/dev/null)
[ -z "$avail" ] && avail=0
if [ "$avail" -lt 10000 ]; then
    echo "PHOTO_NOMEM avail=${avail}kB"
    exit 2
fi
cd /usr/bin/mpp_samples || exit 1

shot() {
    W=$1; H=$2
    sed -e "s/^src_width = .*/src_width = $W/" \
        -e "s/^src_height = .*/src_height = $H/" \
        -e 's/^src_format = .*/src_format = "nv21"/' \
        -e 's/^frame_rate = .*/frame_rate = 20/' \
        -e 's/^drop_frm_num = .*/drop_frm_num = 3/' \
        -e "s/^jpeg_width = .*/jpeg_width = $W/" \
        -e "s/^jpeg_height = .*/jpeg_height = $H/" \
        -e 's/^take_picture_num = .*/take_picture_num = 1/' \
        -e 's/^take_picture_interval = .*/take_picture_interval = 200/' \
        -e "s|^store_dir = .*|store_dir = \"$D\"|" \
        sample_takePicture.conf > /tmp/tp_photo.conf
    rm -f "$D"/pic*.jpg 2>/dev/null
    ./sample_takePicture -path /tmp/tp_photo.conf > /tmp/tp_photo.log 2>&1
    rc=$?
    newest=$(ls -t "$D"/pic*.jpg 2>/dev/null | sed -n 1p)
    if [ -n "$newest" ]; then
        # 板上 RTC 没电时 date 是 1970，用递增编号命名更可读
        n=1
        while [ -e "$D/photo-$(printf %04d $n).jpg" ]; do
            n=$((n + 1))
        done
        mv "$newest" "$D/photo-$(printf %04d $n).jpg"
        sync
        echo "PHOTO_OK $D/photo-$(printf %04d $n).jpg ${W}x${H}"
        return 0
    fi
    return 1
}

if shot 640 480; then exit 0; fi
echo "PHOTO_FAIL"
exit 1
