# imgview / imgthumb / mjpegplay

相册/播放器用的小工具，C + libjpeg。

| 工具 | 作用 |
|---|---|
| `imgview` | 按屏幕尺寸 DCT 缩放解码 JPEG，直接写 fb0 |
| `imgthumb` | 生成小尺寸 BGRA 缩略图（相册网格） |
| `mjpegplay` | 播放 MJPEG AVI，stdin 控制 `p/l/r/q` |

这些工具已编译进镜像（`/usr/bin/imgview`、`/usr/bin/imgthumb`、`/usr/bin/mjpegplay_ctrl`）。  
源码仅作参考；构建需要 SDK 交叉工具链，构建说明暂不随用户文档提供。
