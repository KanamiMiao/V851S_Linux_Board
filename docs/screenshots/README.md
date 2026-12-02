# 界面截图

当前截图由 **v0.17.5 GUI 源码** 在 PC 离屏渲染（480×800），位于 `docs/screenshots/`：

| 文件 | 页面 |
|---|---|
| `s_home.png` | 主页 |
| `s_camera.png` | 相机（重启预览轮盘） |
| `s_camera_photo.png` | 相机（拍照模式） |
| `s_camera_record.png` | 相机（录像模式） |
| `s_gallery.png` | 相册（离屏空状态） |
| `s_settings.png` | 设置 |
| `s_system.png` | 系统 |
| `s_network.png` / `s_wifi.png` | 网络（离屏空状态） |
| `s_novel.png` / `s_music.png` | 小说/音乐（离屏空状态） |
| `s_boot.png` | 启动 |
| `s_diag.png` / `s_about.png` | 诊断/关于 |

> 离屏环境没有 `/mnt/UDISK` 媒体、没有 WiFi，因此相关页面是空状态；这些截图适合做布局说明，正式展示可再补真机截图。
> 相机页面离屏无预览画面（预览透明洞为黑），真机截图时才有摄像头画面。

生成方式（PC）：

```sh
cd software/v851s_ui
python3 main.py --offscreen --shots home,camera,gallery,settings,system,network,novel,music,boot,wifi,diag,about --shots-dir /tmp/shots
```

注意：在板上不要一次渲染所有页面（内存紧张），文档截图建议在 PC 生成。
