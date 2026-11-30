# -*- coding: utf-8 -*-
"""控件层：状态栏 / 提示栏 / 列表 / 弹窗 / Toast。

布局常量对应设计文档《V851S_界面设计构思.md》§2 与 §5：
    状态栏 y 0..47    内容区 y 48..739    提示栏 y 740..799
    提示栏 6 格 x 80px（顺序 back/up/down/left/right/ok，无效键画暗灰）
    列表行高 64 + 间距 8（pitch 72），一级列表可见 9 行
"""
from . import colors as C
from . import draw as D
from . import icons as I
from .screen import Surface

W, H = 480, 800
STATUS_H = 48
HINT_H = 60
CONTENT_Y0 = STATUS_H                 # 48
CONTENT_Y1 = H - HINT_H - 1           # 739
HINT_Y0 = H - HINT_H                  # 740

ROW_H = 64
ROW_GAP = 8
ROW_PITCH = ROW_H + ROW_GAP

HINT_ORDER = ("back", "up", "down", "left", "right", "ok")
HINT_SLOT_W = W // len(HINT_ORDER)    # 80

HINT_ICON = {
    "back": I.BACK, "up": I.ARROW_UP, "down": I.ARROW_DOWN,
    "left": I.ARROW_LEFT, "right": I.ARROW_RIGHT, "ok": I.BTN_OK,
}
HINT_LABEL = {
    "back": "返回", "up": "上移", "down": "下移",
    "left": "左", "right": "右", "ok": "确定",
}

# 状态栏/提示栏位图缓存：内容不变时整块拷贝（板上每帧重排字形约 30ms，拷贝仅 3ms）
_BAR_CACHE = {}
_BAR_CACHE_MAX = 12


def _cached_surface(key, w, h, render):
    s = _BAR_CACHE.get(key)
    if s is None:
        s = Surface(w, h)
        render(s)
        if len(_BAR_CACHE) > _BAR_CACHE_MAX:
            _BAR_CACHE.clear()
        _BAR_CACHE[key] = s
    return s


def bar_cache_stat():
    return {"bars": len(_BAR_CACHE)}


class StatusBar(object):
    """顶部状态栏：模式 | 参数 | 存储/电量；录像时变成红色计时（带位图缓存）。"""

    def __init__(self, state):
        self.state = state           # dict: mode_label, params, sd, battery,
                                     #       recording, elapsed, remaining, blink

    def cache_key(self):
        st = self.state
        return ("status", st.get("mode_label"), st.get("params"), st.get("sd"),
                st.get("battery"), bool(st.get("recording")), st.get("elapsed"),
                st.get("remaining"),
                st.get("rec_state") if st.get("recording") else "",
                bool(st.get("warn")),
                int(st.get("blink", 0)) if st.get("recording") else 0)

    def draw(self, scr):
        """直接绘制到任意画布（Screen 或 Surface）。"""
        st = self.state
        bg = C.ACCENT if st.get("recording") else C.PANEL
        scr.rect(0, 0, W - 1, STATUS_H - 1, bg)
        scr.hline(0, W - 1, STATUS_H - 1, C.LINE)
        ty = (STATUS_H - 16) // 2

        # 左：录像时 = 闪烁红点 + 已录时长 + 剩余；否则 = 模式图标 + 名称 + 参数
        x = 10
        if st.get("recording"):
            if int(st.get("blink", 0)) % 2 == 0:
                D.icon(scr, x, (STATUS_H - 12) // 2, I.REC_DOT, C.TEXT, bg)
            x += 15
            if st.get("rec_state") == "starting":
                D.text(scr, x, ty, 16, "启动中…", C.TEXT, bg)
            else:
                x += D.text(scr, x, ty, 16, st.get("elapsed", "00:00:00"), C.TEXT, bg)
                x += 8
                D.text(scr, x, ty, 16, st.get("remaining", ""), C.TEXT, bg)
        else:
            if st.get("warn"):                 # 上次录像/预览出错：左端挂个警示三角
                D.icon(scr, x, (STATUS_H - 12) // 2, I.WARN, C.WARN, bg)
                x += 16
            D.icon(scr, x, (STATUS_H - 12) // 2, I.CAMERA, C.TEXT_DIM, bg)
            x += 16
            x += D.text(scr, x, ty, 16, st.get("mode_label", ""), C.TEXT, bg)
            x += 10
            if st.get("params"):
                D.text(scr, x, ty, 16, st["params"], C.TEXT_DIM, bg)

        # 右：SD + 电量（电量条用矩形填充，图标只画外框）
        rx = W - 12
        if st.get("battery") is not None:
            w, _h = D.icon_size(I.BATTERY)
            bx = rx - w
            D.icon(scr, bx, (STATUS_H - 12) // 2, I.BATTERY, C.TEXT, bg)
            lv = max(1, min(7, int(round(st["battery"] / 100.0 * 7))))
            by = (STATUS_H - 12) // 2 + 3
            scr.rect(bx + 2, by, bx + 1 + lv, by + 3,
                     C.TEXT if st["battery"] > 20 else C.WARN)
            rx = bx - 8
        if st.get("sd"):
            w, _h = D.icon_size(I.SD_CARD)
            col = C.TEXT if st["sd"] == "ok" else C.WARN
            D.icon(scr, rx - w, (STATUS_H - 12) // 2, I.SD_CARD, col, bg)

    def blit(self, scr):
        """带缓存地画到主屏（内容不变时只是 48 行拷贝）。"""
        surf = _cached_surface(self.cache_key(), W, STATUS_H, self.draw)
        scr.blit_surface(surf, 0, 0)


class HintBar(object):
    """底部提示栏：6 格固定顺序，无效键画暗灰（一眼知道哪个键有用，带位图缓存）。"""

    @staticmethod
    def cache_key(hints):
        parts = []
        for k in HINT_ORDER:
            label, enabled = hints.get(k, (None, False))
            parts.append((k, label, bool(enabled)))
        return ("hint",) + tuple(parts)

    def draw(self, scr, hints):
        """直接绘制到任意画布。"""
        scr.rect(0, 0, W - 1, HINT_H - 1, C.PANEL)
        scr.hline(0, W - 1, 0, C.LINE)
        for i, key in enumerate(HINT_ORDER):
            cx = i * HINT_SLOT_W + HINT_SLOT_W // 2
            label, enabled = hints.get(key, (None, False))
            fg = C.TEXT if enabled else C.TEXT_OFF
            if enabled and key == "ok":
                fg = C.FOCUS_EDGE
            D.icon_center(scr, cx, 6, HINT_ICON[key], fg, C.PANEL, scale=2)
            txt = label if label is not None else HINT_LABEL[key]
            if txt:
                D.text_center(scr, cx, 6 + 24 + 3, 16, txt, fg, C.PANEL)

    def blit(self, scr, hints):
        """带缓存地画到主屏（推荐用法）。"""
        surf = _cached_surface(self.cache_key(hints), W, HINT_H,
                               lambda s: self.draw(s, hints))
        scr.blit_surface(surf, 0, HINT_Y0)

class ListView(object):
    """一级列表：名称 + 可选右侧值（< 值 >）。焦点行 = 高亮底 + 左侧 4px 条。"""

    def __init__(self, items, focus=0, top=0):
        # items: {"label", "value", "kind": "value|sub|info", "enabled", "icon"}
        self.items = items
        self.focus = focus
        self.top = top

    # ---------- 导航 ----------
    @staticmethod
    def visible_rows(y0, y1):
        return max(1, (y1 - y0 + 1) // ROW_PITCH)

    def move(self, delta, y0, y1):
        n = len(self.items)
        if n == 0:
            return False
        old = self.focus
        idx = self.focus
        for _ in range(n):
            idx = max(0, min(n - 1, idx + delta))
            if idx == self.focus and idx == old:
                break
            if self.items[idx].get("enabled", True):
                break
            if (delta > 0 and idx == n - 1) or (delta < 0 and idx == 0):
                break
        self.focus = idx
        rows = self.visible_rows(y0, y1)
        if self.focus < self.top:
            self.top = self.focus
        elif self.focus >= self.top + rows:
            self.top = self.focus - rows + 1
        return self.focus != old

    def current(self):
        return self.items[self.focus] if self.items else None

    # ---------- 绘制 ----------
    def hit_rect(self, index, y0):
        y = y0 + (index - self.top) * ROW_PITCH
        return (8, y, W - 9, y + ROW_H - 1)

    @staticmethod
    def row_y0(y0, title=None):
        """列表实际起始 y（有标题时下移）。"""
        if title:
            return y0 + 8 + 30 + 10
        return y0

    def draw_row(self, scr, i, row_y0):
        """只画某一行（局部重绘用）。"""
        it = self.items[i]
        x0, yr0, x1, yr1 = self.hit_rect(i, row_y0)
        focused = (i == self.focus)
        enabled = it.get("enabled", True)
        bg = C.FOCUS if focused else C.PANEL
        scr.rect(x0, yr0, x1, yr1, bg)
        if focused:
            scr.rect(x0, yr0, x0 + 3, yr1, C.FOCUS_EDGE)   # 左侧高亮条
        fg = C.TEXT if focused else C.TEXT_DIM
        if not enabled:
            fg = C.TEXT_OFF
        ty = yr0 + (ROW_H - 16) // 2
        tx = x0 + 12
        if it.get("icon"):
            big = it.get("icon_big", False)
            D.icon(scr, tx, yr0 + (ROW_H - (24 if big else 12)) // 2,
                   it["icon"], fg, bg, scale=2 if big else 1)
            tx += 34 if big else 18
        D.text(scr, tx, ty, 16, it.get("label", ""), fg, bg)
        val = it.get("value")
        if val is not None:
            kind = it.get("kind", "value")
            if kind == "value":
                txt = "< %s >" % val
            elif kind == "sub":
                txt = "%s >" % val
            else:
                txt = str(val)
            vfg = C.TEXT if focused else C.TEXT_DIM
            if not enabled:
                vfg = C.TEXT_OFF
            D.text_right(scr, x1 - 12, ty, 16, txt, vfg, bg)

    def draw(self, scr, y0, y1, title=None):
        row_y0 = y0
        if title:
            ty = y0 + 8
            D.text(scr, 12, ty, 24, title, C.TEXT)
            scr.hline(12, W - 13, ty + 30, C.LINE)
            row_y0 = self.row_y0(y0, title)
        rows = self.visible_rows(row_y0, y1)
        for i in range(self.top, min(len(self.items), self.top + rows)):
            self.draw_row(scr, i, row_y0)
        # 滚动条（右侧 4px）
        if len(self.items) > rows:
            scr.vline(W - 5, row_y0, y1, C.PANEL_HI)
            th = max(20, (y1 - row_y0) * rows // len(self.items))
            span = max(1, len(self.items) - rows)
            ty = row_y0 + (y1 - row_y0 - th) * self.top // span
            scr.rect(W - 5, ty, W - 4, ty + th, C.FOCUS)

class ModalBox(object):
    """模态确认框：420x240 居中，OK=是 / back=否（左右键在按钮间移动）。"""

    def __init__(self, title, message="", buttons=("是", "否"), focus=1):
        self.title = title
        self.message = message
        self.buttons = list(buttons)
        self.focus = focus
        self.result = None

    def rect(self):
        w, h = 420, 240
        x0 = (W - w) // 2
        y0 = (H - h) // 2
        return x0, y0, x0 + w - 1, y0 + h - 1

    def move(self, delta):
        self.focus = max(0, min(len(self.buttons) - 1, self.focus + delta))

    def draw(self, scr):
        x0, y0, x1, y1 = self.rect()
        scr.rect(x0 + 2, y0 + 2, x1 - 2, y1 - 2, C.PANEL_HI)
        scr.border(x0, y0, x1, y1, C.FOCUS_EDGE, 2)
        D.text_center(scr, W // 2, y0 + 26, 24, self.title, C.TEXT, C.PANEL_HI)
        if self.message:
            D.text_center(scr, W // 2, y0 + 74, 16, self.message, C.TEXT_DIM, C.PANEL_HI)
        bw, bh = 160, 48
        bx = W // 2 - bw - 10
        by = y1 - bh - 32
        for i, b in enumerate(self.buttons):
            focused = (i == self.focus)
            bg = C.FOCUS if focused else C.PANEL
            scr.rect(bx, by, bx + bw - 1, by + bh - 1, bg)
            if focused:
                scr.border(bx, by, bx + bw - 1, by + bh - 1, C.FOCUS_EDGE, 2)
            D.text_center(scr, bx + bw // 2, by + (bh - 16) // 2, 16, b,
                          C.TEXT if focused else C.TEXT_DIM, bg)
            bx += bw + 20


class Toast(object):
    """底部浮起提示，duration 秒后自动消失（由 App 计时）。"""

    def __init__(self, msg, duration=1.5, warning=False):
        self.msg = msg
        self.duration = duration
        self.warning = warning
        self.t_end = None

    def start(self, now):
        self.t_end = now + self.duration

    def expired(self, now):
        return self.t_end is not None and now >= self.t_end

    def draw(self, scr):
        h = 72
        x0 = 12
        y0 = CONTENT_Y1 - h - 12
        w = W - 24
        scr.rect(x0 + 2, y0 + 2, x0 + w - 3, y0 + h - 3, C.PANEL)
        scr.border(x0, y0, x0 + w - 1, y0 + h - 1,
                   C.WARN if self.warning else C.FOCUS_EDGE, 2)
        D.text_center(scr, W // 2, y0 + (h - 16) // 2, 16, self.msg, C.TEXT, C.PANEL)
