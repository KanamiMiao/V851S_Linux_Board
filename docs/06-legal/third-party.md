# 第三方组件与来源

> 发布镜像前请核对每一项的许可证与再分发要求；本仓库不包含 Allwinner SDK 源码/二进制库。

| 组件 | 用途 | 来源/许可证（需核对） |
|---|---|---|
| Allwinner Tina Linux SDK | 内核/rootfs/驱动 | 全志官方，按其许可 |
| eyesee-mpp / MPP 库 | VI/VO/VENC/VDEC | 全志 SDK 内，按其许可 |
| sample_virvi2vo（定制） | 预览/录像/拍照 | 基于 SDK sample 修改，随 SDK 许可 |
| busybox | 基础 shell/工具 | GPL-2.0 |
| dropbear | SSH | MIT 类 |
| wpa_supplicant/wpa_cli | WiFi | BSD |
| Python 3 | GUI 运行时 | PSF License |
| libjpeg-turbo / libpng | imgview/imgthumb/mjpegplay | IJG/BSD/zlib 类 |
| mpg123 | MP3 播放 | LGPL-2.1 |
| ALSA / aplay / arecord / amixer | 音频 | LGPL/GPL |
| DejaVu Sans（v851s-latin.ttf） | 西文字体 | Bitstream Vera License |
| Droid Sans Fallback（v851s-cjk.ttf） | 中文字体 | Apache-2.0 |
| fbterm（可选） | 命令行模式 | 按其许可证 |

本仓库 `software/v851s_ui/LICENSES/` 放了项目用到的部分许可证文本（Apache-2.0 / OFL-1.1 / APL-1.0）。  
发布 Release 时建议附上 `THIRD-PARTY-NOTICES.md` 摘要，并注明镜像内各组件版本。
