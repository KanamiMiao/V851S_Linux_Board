# imgview / imgthumb / mjpegplay

相册/播放器用的小工具，C + libjpeg。

| 工具 | 作用 |
|---|---|
| `imgview` | 按屏幕尺寸 DCT 缩放解码 JPEG，直接写 fb0 |
| `imgthumb` | 生成小尺寸 BGRA 缩略图（相册网格） |
| `mjpegplay` | 播放 MJPEG AVI，stdin 控制 `p/l/r/q` |

## 构建

```sh
SDK_DIR=$HOME/tina-v853-open ./software/tools/imgview/build.sh
# 可指定输出路径：./build.sh <imgview> <imgthumb> <mjpegplay_ctrl>
```

产物安装到板上：

```sh
/usr/bin/imgview
/usr/bin/imgthumb
/usr/bin/mjpegplay_ctrl   # 播放器，支持 stdin p/l/r/q 控制
```

> 仓库不包含预编译二进制；请用对应 SDK 工具链构建。
