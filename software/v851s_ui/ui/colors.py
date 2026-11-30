# -*- coding: utf-8 -*-
"""颜色令牌（0xAARRGGBB，与固件 ui.py 的数值约定一致，写入时按 little-endian 4 字节）。"""

BG          = 0xFF101018   # 页面背景
PANEL       = 0xFF1C2030   # 面板 / 未选中行
PANEL_HI    = 0xFF283048   # 面板（略亮，用于卡片/分组）
FOCUS       = 0xFF3A6EA5   # 焦点高亮
FOCUS_EDGE  = 0xFF6EA8E0   # 焦点描边（比 FOCUS 亮）
ACCENT      = 0xFFE04040   # 强调 / 录制红
OK_GREEN    = 0xFF40C060   # 成功
WARN        = 0xFFE0A020   # 警告（丢帧/写卡慢）
TEXT        = 0xFFFFFFFF   # 主要文字
TEXT_DIM    = 0xFFA8B0C0   # 次要文字
TEXT_OFF    = 0xFF556070   # 禁用 / 无效键
LINE        = 0xFF303848   # 分隔线 / 边框
BLACK       = 0xFF000000

# 预览占位图的配色（真机由 VO 硬件层送显，原型用色块模拟）
PREVIEW_BG  = 0xFF123040
PREVIEW_GRID= 0xFF20506A
PREVIEW_TXT = 0xFF88C0E0
