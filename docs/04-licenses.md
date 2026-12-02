# 许可证与第三方组件

本仓库包含多种类型的内容，**不是所有内容都适用同一个许可证**：

| 内容 | 许可证 | 文件 |
|---|---|---|
| 软件源码（GUI、脚本、工具） | **MIT** | [../LICENSE](../LICENSE) |
| 文档（`docs/`、`hardware/*.md`、焊接教程 docx） | **CC BY-SA 4.0** | 本文件 |
| 硬件设计（原理图/PCB/BOM/Gerber） | 以嘉立创开源工程页面为准 | [嘉立创工程](https://oshwhub.com/eda_xmaobrkph/project_xxfjurcx) |
| 固件镜像（Release 附件） | 包含第三方组件，**不是纯 MIT**，按“现状”提供 | 见下方第三方组件 |
| 字体 | 各自许可证（Apache-2.0 / Bitstream Vera 等） | `software/v851s_ui/fonts/README.md` + `software/v851s_ui/LICENSES/` |

## 软件 MIT

见根目录 [LICENSE](../LICENSE)。

## 文档 CC BY-SA 4.0

除特别标注外，本仓库中的 Markdown/图片/表格文档采用  
**Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)**。

你可以自由复制、修改、再分发，但需保留署名并以相同许可证共享衍生文档。

## 硬件

原理图/PCB/BOM/Gerber 已发布在嘉立创开源硬件平台，许可证以该工程页面为准；  
本仓库中的“板载资源/接口/焊接说明”属于文档，适用 CC BY-SA 4.0。  
硬件设计**不**在本仓库内重复分发。

## 固件镜像

镜像由 Allwinner Tina SDK、MPP 二进制库、busybox、Python、字体等组成，  
各组件的许可证/再分发条款独立；本仓库只以“方便使用”为目的提供构建产物，  
不对镜像整体做 MIT 授权。商业使用/再分发前请自行核对各组件许可证（尤其 Allwinner SDK/MPP）。

## 第三方组件

| 组件 | 用途 | 来源/许可证（需核对） |
|---|---|---|
| Allwinner Tina Linux SDK | 内核/rootfs/驱动 | 全志官方，按其许可 |
| eyesee-mpp / MPP 库 | VI/VO/VENC/VDEC | 全志 SDK 内，按其许可 |
| sample_virvi2vo（定制） | 预览/录像/拍照 | 基于 SDK sample 修改，随 SDK 许可 |
| busybox | 基础 shell/工具 | GPL-2.0 |
| dropbear | SSH | MIT 类 |
| wpa_supplicant/wpa_cli | WiFi | BSD |
| Android adbd | 有线/无线 ADB | Apache-2.0（以实际版本为准） |
| Python 3 | GUI 运行时 | PSF License |
| libjpeg-turbo / libpng | imgview/imgthumb/mjpegplay | IJG/BSD/zlib 类 |
| mpg123 | MP3 播放 | LGPL-2.1 |
| ALSA / aplay / arecord / amixer | 音频 | LGPL/GPL |
| DejaVu Sans（v851s-latin.ttf） | 西文字体 | Bitstream Vera License |
| Droid Sans Fallback（v851s-cjk.ttf） | 中文字体 | Apache-2.0 |
| fbterm（可选） | 命令行模式 | 按其许可证 |

本仓库 `software/v851s_ui/LICENSES/` 放了项目用到的部分许可证文本（Apache-2.0 / OFL-1.1 / APL-1.0）。  
发布 Release 时建议附上 `THIRD-PARTY-NOTICES.md` 摘要，并注明镜像内各组件版本。

## 免责声明

本项目为个人 DIY 项目，按“现状”提供，不提供任何明示或暗示担保。  
焊接、上电、刷机、修改系统均有风险，请自行评估并承担后果。
