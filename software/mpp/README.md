# 定制 MPP 预览/录像 sample

本目录是 eyesee-mpp `sample_virvi2vo` 的定制源码快照（`sample_virvi2vo/`），用于：

- VI 手动取帧 → VO 送显（原 tunnel 方式拿不到帧）；
- `SIGUSR1` 拍照、`SIGUSR2` 开始/停止录像；
- 硬件 MJPEG 编码、软件 libjpeg 回退、AVI 封装。

源码仅作阅读/审计；构建需要完整 Tina SDK 与 MPP 库，构建说明暂不随公开用户文档提供。
