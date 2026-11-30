# -*- coding: utf-8 -*-
"""v851s_ui：V851s 手持录像机"无触摸 6 键 UI"（静态原型 + 输入层）。

模块：
  screen   屏幕抽象（真机 /dev/fb0 mmap / host 离屏）
  draw     绘制原语（8x8 ASCII 放大 + 16/24 中文点阵 + 图标）
  widgets  状态栏 / 提示栏 / 列表 / 弹窗 / Toast
  keys     输入层（sysfs GPIO + poll、stdin 模拟、多后端合并）
  pages    页面集合（主界面/录像/拍照/相册/设置/关于 + 快捷菜单/系统菜单）
  app      应用框架（页面栈 + 键分发 + 渲染循环）
"""
__version__ = "1.0.0-prototype"
