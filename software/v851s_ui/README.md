# v851s_ui

V851S「喵喵派」GUI，纯 Python 3（标准库），直接写 `/dev/fb0`，6 键 + 可选 USB 键盘。

- 版本：见 `VERSION`（当前 0.17.4）
- 文档：根目录 `docs/03-gui/`、`docs/05-development/architecture.md`
- 字体：`fonts/`（DroidSansFallback + DejaVu，许可证见 `LICENSES/`）

## 本地运行（PC 离屏）

```sh
python3 main.py --help
python3 main.py --render      # 离屏渲染到文件（按代码支持为准）
```

## 板上运行

```sh
cd /mnt/UDISK/gui/current
python3 main.py --fb /dev/fb0 --preview mpp --keys gpio,evdev
# 或直接
gui
```

## 目录

- `ui/`：页面、绘制、按键、预览、音频、网络等模块；
- `main.py`：入口/参数解析；
- `takephoto.sh`：兼容旧拍照调用；
- `VERSION`：版本号（与镜像/Release 对应）。

> 本目录是当前板上运行代码的快照（0.17.4）。旧开发文档在 `docs/05-development/legacy/`。
