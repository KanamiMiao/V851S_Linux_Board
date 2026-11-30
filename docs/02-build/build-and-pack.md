# 构建与打包（命令大全）

> 以下命令在 **PC 的 SDK 根目录** 执行（`tina-v853-open`）。  
> 只替换 GUI/工具时通常不需要重编内核；完整流程如下。

## 1. 进入 SDK

```sh
cd $HOME/tina-v853-open
export SDK_DIR=$PWD
```

## 2. 完整构建

```sh
./build.sh
```

首次会进入配置菜单（选择 `v851s` / `lizard` 板级配置）。  
非交互/增量构建可用子命令：

```sh
./build.sh kernel          # 只编内核 → kernel/linux-4.9/output/zImage
./build.sh bootimg         # 生成 boot.img（打包内核/dtb）
./build.sh openwrt_rootfs  # 只重编 rootfs（含 GUI/工具）
./build.sh pack            # 打包整机镜像
```

> 不同 SDK 子命令略有差异；以你的 SDK `./build.sh --help`/README 为准。

## 3. 只更新 GUI（不重编内核）

1. 把当前 GUI 源码放到 SDK 板级 overlay：

```sh
# GUI 源码 → busybox-init-base-files/usr/share/v851s_ui
./software/system/image_install.sh   # TODO：发布前完善，见脚本
```

2. 重编 rootfs 并打包：

```sh
./build.sh openwrt_rootfs
./build.sh pack
```

3. 也可以不改镜像，直接 UDISK 热更新（推荐日常调试）：

```sh
BOARD=root@192.168.1.88 ./scripts/deploy-gui.sh
```

## 4. 定制 MPP sample（预览/录像）

见 `software/mpp/README.md`（TODO：补充完整链接参数）。核心步骤：

- 用 SDK 对应交叉编译器；
- 重编 `sample_virvi2vo`（已加入快照/录像/硬件编码逻辑）；
- 产物安装为 `/usr/bin/mpp_samples/sample_virvi2vo_snap`。

## 5. 打包产物

| 产物 | 路径 |
|---|---|
| 整机镜像 | `out/v851s/lizard/openwrt/v851s_linux_lizard_uart0.img` |
| boot.img | `out/v851s/lizard/openwrt/boot.img` |
| rootfs | `out/v851s/lizard/openwrt/rootfs.img` |
| zImage | `kernel/linux-4.9/output/zImage` |

## 6. 校验镜像

```sh
md5sum out/v851s/lizard/openwrt/v851s_linux_lizard_uart0.img
ls -l out/v851s/lizard/openwrt/v851s_linux_lizard_uart0.img
```

快速抽查 rootfs 内容：

```sh
unsquashfs -d /tmp/rootfs out/v851s/lizard/openwrt/rootfs.img
cat /tmp/rootfs/usr/share/v851s_ui/VERSION
ls /tmp/rootfs/etc/init.d/S99gui /tmp/rootfs/usr/bin/gui
rm -rf /tmp/rootfs
```

## 7. 发布 Release

```sh
./scripts/release.sh v0.17.4
```

脚本会：计算 md5/sha256、可选 zstd 压缩、生成 release notes 模板（上传 GitHub Releases 由人工确认）。
