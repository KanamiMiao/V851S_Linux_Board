# SDK 准备

> 本仓库**不包含、也不再分发全志 Tina SDK**；请从全志官方/代理渠道获取对应版本 SDK。  
> 这里只说明版本对应关系、需要打的补丁、以及目录放置方式。

## 1. SDK 来源

- 全志 Tina Linux SDK（V851S / sun8iw21p1，Tina 5.x，Linux 4.9）
- 具体版本/commit：**TODO**（发布时补充，建议锁定一个可复现的 tag）
- 官方获取方式：全志开发者社区/代理（以官方许可为准）

## 2. 目录约定

本仓库脚本默认 SDK 路径：

```sh
export SDK_DIR=$HOME/tina-v853-open
```

目录结构（SDK 内部）：

```
tina-v853-open/
├── build.sh
├── out/v851s/lizard/openwrt/…
└── openwrt/target/v851s/v851s-lizard/busybox-init-base-files/
    ├── etc/init.d/S99gui
    ├── etc/init.d/S97dropbear-wd
    └── usr/
        ├── bin/gui
        ├── bin/mpp_samples/sample_virvi2vo_snap
        ├── bin/mjpegplay_ctrl
        └── share/v851s_ui/
```

## 3. 需要合入的改动

本项目的核心改动不在 SDK 主线里，发布时需要以**补丁/替换文件**方式加入：

1. **GUI 与系统脚本**：`software/v851s_ui/`、`software/system/` → 按 `software/system/image_install.sh` 投放；
2. **定制预览/录像 sample**：`software/mpp/sample_virvi2vo/` → 替换 SDK 中 `eyesee-mpp-middleware/sample/sample_virvi2vo` 对应文件后重编；
3. **相册/播放器工具**：`software/tools/imgview/` → 编译后安装到 `/usr/bin/imgview`、`/usr/bin/imgthumb`、`/usr/bin/mjpegplay_ctrl`；
4. **内核/dts 改动**：见 `docs/05-development/legacy/内核与dts改动.md`（屏参、GPIO 等）；
5. **初始化脚本**：`S99gui`、`S97dropbear-wd` 放入 `/etc/init.d/` 并 `chmod +x`。

> TODO：发布前补充可直接 `git apply` 的补丁集（`patches/`），以及 SDK 编译验证过的 commit。

## 4. 主机环境

- Linux x86_64（推荐 Ubuntu 20.04/22.04）；
- 磁盘空间 ≥ 100GB；
- 已安装 SDK 要求的依赖（以 SDK README 为准）；
- 串口工具（minicom/picocom）、TF 卡读卡器。

## 5. 验证清单

- [ ] SDK 能完整 `./build.sh` 出镜像；
- [ ] 打上本项目 GUI/工具后镜像仍能启动；
- [ ] 屏幕、按键、摄像头、音频、网络逐项验证；
- [ ] 记录 SDK commit、工具链版本、镜像 md5。
