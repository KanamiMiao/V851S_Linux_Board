# v851s_ui

V851S「喵喵派」GUI，纯 Python 3（标准库），直接写 `/dev/fb0`，6 键 + 可选 USB 键盘。

- 版本：见 `VERSION`（当前 0.17.4）
- 用户文档：`docs/03-gui/usage.md`、`docs/03-gui/keymap.md`
- 字体：`fonts/`（DroidSansFallback + DejaVu，许可证见 `LICENSES/`）

## 目录

- `ui/`：页面、绘制、按键、预览、音频、网络等模块；
- `main.py`：入口/参数解析；
- `takephoto.sh`：兼容旧拍照调用；
- `VERSION`：版本号（与镜像/Release 对应）。

> 普通用户不需要直接运行这些源码；镜像已包含 GUI。构建/开发文档暂不公开。
