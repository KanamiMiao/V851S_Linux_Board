# 定制 MPP 预览/录像 sample

`sample_virvi2vo/` 是 eyesee-mpp `sample_virvi2vo` 的定制版，源码快照见 `sample_virvi2vo.c`。

## 与原生 sample 的差异

- VI 手动 GetFrame → `AW_MPI_VO_SendFrame` 送显（原 tunnel 方式拿不到帧）；
- `SIGUSR1`：当前帧快照 → `/tmp/preview_snap.jpg` + `.ok`；
- `SIGUSR2`：开始/停止 MJPEG AVI 录像（硬件 VENC，失败回退软件 libjpeg）；
- 录像按帧写 AVI，音频由 GUI 用 arecord 侧录、停止后合并；
- 硬件拍照：≤50 万像素 VENC 单帧，720p 回退软件。

## 编译

需要 Tina SDK 的 eyesee-mpp-middleware 源码树 + 交叉工具链。示例（具体路径/链接参数随 SDK 版本）：

1. 用 SDK 的 `arm-openwrt-linux-muslgnueabi-gcc` 编译 `sample_virvi2vo.c`；
2. 链接 MPP 静态/动态库、ISP 库、libjpeg、libstdc++；
3. 安装为 `/usr/bin/mpp_samples/sample_virvi2vo_snap`。

> TODO：发布前补充一条可复现的完整编译/链接命令（或 Makefile）。

## 配置

`sample_virvi2vo.conf`：采集尺寸、显示矩形、layer 等；GUI 运行时会按当前预览分辨率生成 `/tmp/v851s_vo.conf`。
