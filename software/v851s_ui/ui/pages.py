# -*- coding: utf-8 -*-
"""页面集合（静态原型，不接相机）：主界面 / 录像 / 拍照 / 相册 / 设置 / 关于 + 快捷菜单/系统菜单。

沿用设计文档《V851S_界面设计构思.md》的按键语义：
  主界面：back=菜单  ok=起录（长按=快速起录）  left/right=切换模式
  录像中：ok=停止   up=暂停/继续   back=停止并返回
  列表页：up/down=移动  ok=进入   left/right=改值  back=上一级
"""
import os
import re
import signal
import subprocess
import time

from . import colors as C
from . import draw as D
from . import icons as I
from . import audio
from . import backlight as bl
from .book import Book
from . import wifi
from . import bootflags
from .app import Page
from .widgets import (ListView, ModalBox, CONTENT_Y0, CONTENT_Y1, W, H, ROW_PITCH, STATUS_H)

# 诊断页要用：仓库根（读 VERSION）与 GUI 日志路径（ui.sh / 启动器默认写这里）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = "/mnt/UDISK/v851s_ui.log"

MONTH_DAY = time.strftime("%m-%d %H:%M")

DEFAULT_CFG = {
    "rec_res": "1280x720", "rec_fps": "30", "rec_bitrate": "8Mbps",
    "rec_dur": "3 分钟", "rec_audio": "开",
    "pho_res": "1920x1080", "pho_burst": "1 张",
    "disp_bright": "100%", "disp_off": "关", "disp_hint": "开",
    "ver": "V1.0.0-proto", "temp": "46 C", "sd_free": "23.4 GB / 32 GB",
    'bright': '60',          # 屏幕背光（百分比；板上开机默认 150/255 ≈ 60%）
    'novel_size': '22',
    'novel_lh': '1',      # 阅读行距：0=紧凑 1=标准 2=宽松
    'novel_theme': '0',   # 阅读主题：0=深色 1=米白 2=护眼
    'music_mode': 'seq',  # 播放模式：seq=顺序 one=单曲 shuffle=随机
    'cfg_version': 3,
    'font': 'auto',      # 默认随镜像黑体（全套中文）；设置页可换宋/楷
    'screen_rotate': '0',    # 屏幕方向（已撤销旋转；保留旧键避免配置报错）
    'key_swap': '0',       # 方向键是否对调（倒装/换摆放时用）
    'cam_res': "360x640",     # 预览分辨率默认一半（设置里只存，进相机页生效）
    'photo_res': "360x640",   # 拍照默认一半（最高 720x1280 容易内存不足；相机页可改）
    'video_scale': "2",       # 录像默认一半（1/2/3）
    'spk_vol': "75",
}


def draw_preview(app, scr, note="", paused=False):
    """预览区。

    真机预览进程在跑时：把这块矩形**挖成透明洞**（A=0），MPP VO 视频层从下面透出来，
    我们只叠 OSD（描边 + 参数角标 + 提示文字），所以文字仍然是"压在视频上"的。
    预览没跑时退回原来的网格占位图（一眼能看出此刻没有画面）。

    说明：文字/图标都带底色绘制（OSD 风格），既避免"透明逐像素写"的性能坑，
    也让叠加文字在视频/网格上更清晰。
    """
    rect = app.preview_rect()
    if rect and app.preview_visible():
        x0, y0, w, h = rect
        x1, y1 = x0 + w - 1, y0 + h - 1
        scr.punch((x0, y0, x1, y1))              # ← 透明洞，视频从这里透出来
        scr.border(x0, y0, x1, y1, C.LINE)
        params = app.state.get("params", "")
        if params:
            scr.rect(x0 + 8, y0 + 10, x0 + 8 + D.text_width(16, params) + 8, y0 + 34,
                     C.PANEL)
            D.text(scr, x0 + 12, y0 + 14, 16, params, C.TEXT, C.PANEL)
        if note:
            scr.rect(x0 + 8, y1 - 34, x0 + 8 + D.text_width(16, note) + 8, y1 - 10,
                     C.PANEL)
            D.text(scr, x0 + 12, y1 - 30, 16, note, C.TEXT, C.PANEL)
        if paused:
            cy = (y0 + y1) // 2
            scr.rect(x0, cy - 40, x1, cy + 40, C.BLACK)
            D.text_center(scr, (x0 + x1) // 2, cy - 12, 24, "已暂停", C.TEXT, C.BLACK)
        return

    scr.rect(0, CONTENT_Y0, W - 1, CONTENT_Y1, C.PREVIEW_BG)
    for x in range(0, W, 60):
        scr.vline(x, CONTENT_Y0, CONTENT_Y1, C.PREVIEW_GRID)
    for y in range(CONTENT_Y0, CONTENT_Y1 + 1, 60):
        scr.hline(0, W - 1, y, C.PREVIEW_GRID)
    cy = (CONTENT_Y0 + CONTENT_Y1) // 2
    D.icon_center(scr, W // 2, cy - 16, I.CROSSHAIR, C.PREVIEW_TXT,
                  C.PREVIEW_BG, scale=2)
    hint = "预览占位（VO 硬件层）"
    if app.preview is not None and app.preview.cfg["mode"] != "mpp":
        hint = "预览未启用（--preview none）"
    elif app.preview_warned:
        hint = "预览中断（%s）" % (app.preview.msg or "")
    D.text_center(scr, W // 2, cy + 24, 16, hint, C.PREVIEW_TXT, C.PREVIEW_BG)
    scr.rect(8, CONTENT_Y0 + 10, 8 + D.text_width(16, "1280x720  30fps") + 8,
             CONTENT_Y0 + 34, C.PREVIEW_BG)
    D.text(scr, 12, CONTENT_Y0 + 14, 16, "1280x720  30fps",
           C.PREVIEW_TXT, C.PREVIEW_BG)
    if note:
        scr.rect(8, CONTENT_Y1 - 34, 8 + D.text_width(16, note) + 8, CONTENT_Y1 - 10,
                 C.PREVIEW_BG)
        D.text(scr, 12, CONTENT_Y1 - 30, 16, note, C.PREVIEW_TXT, C.PREVIEW_BG)
    if paused:
        scr.rect(0, cy - 40, W - 1, cy + 40, C.BLACK)
        D.text_center(scr, W // 2, cy - 12, 24, "已暂停", C.TEXT, C.BLACK)


class HomePage(Page):
    """主页：品牌 + 版本号 + 功能列表（上下选、ok 进入）。

    只保留"实时预览"这条相机链路：录像/拍照 2026-09-19 下线（见 CHANGELOG），
    原因是预览/录像/拍照要轮流独占同一颗 VIN，每次切换都要赌能不能再开流，
    在 54MB 内存下还会被内核 OOM 杀样本 -> D 状态占死 VIN，bug 无穷。
    """
    title = "主页"
    ITEMS = ("设置", "系统", "相机", "相册", "小说", "音乐", "网络", "命令行")
    # 2026-11-27：主页加图标（icon 用 ui/icons.py 的 12x12 点阵，scale=2 -> 24px）
    ITEMS_ICON = {"设置": I.SLIDERS, "系统": I.GEAR, "相机": I.CAMERA,
                  "相册": I.PHOTO, "小说": I.BOOK, "音乐": I.MUSIC,
                  "网络": I.WIFI, "命令行": I.TERMINAL}

    def __init__(self, app):
        Page.__init__(self, app)
        self.focus = 0

    def enter(self):
        self.app.state["mode"] = "home"
        self.app.state["mode_label"] = "喵喵派"
        self.app.state["params"] = "v" + _version()

    def hints(self):
        return {"up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.ITEMS) - 1),
                "ok": ("进入", True), "back": ("菜单", True),
                "left": ("—", False), "right": ("—", False)}

    def key(self, ev):
        app = self.app
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(len(self.ITEMS) - 1, self.focus + d))
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "back":
            app.toast("主页：左右=选项，ok=进入（命令行在列表最后）")
            return True                     # 老式快捷菜单已删除（2026-09-20 用户要求）
        if ev.action == "long" and ev.key == "ok":
            self._take_photo()
            return True
        if ev.action == "click" and ev.key == "ok":
            if self.ITEMS[self.focus] == "命令行":
                app.enter_console()         # 退出码 42 -> 启动器起 fbterm（见 App.enter_console）
                return True
            cls = {"设置": SettingsPage, "相机": CameraPage, "系统": SystemPage,
                   "相册": GalleryPage, "小说": NovelPage, "音乐": MusicPage,
                   "网络": NetworkPage}.get(self.ITEMS[self.focus])
            if cls is not None:
                if cls is CameraPage:
                    app.push(cls(app))       # 相机页每次新建（预览洞/状态不复用）
                else:
                    app.push_cached(cls)     # 其余页面复用实例，enter 时刷新
            return True
        return False

    def draw(self, scr):
        y = CONTENT_Y0 + 24
        D.text_center(scr, W // 2, y, 24, "喵喵派", C.TEXT)
        y += 40
        D.text_center(scr, W // 2, y, 16,
                      "v%s   V851s 480x800" % _version(), C.TEXT_DIM)
        y += 24
        scr.hline(40, W - 41, y, C.LINE)
        y += 14
        for i, label in enumerate(self.ITEMS):
            focused = (i == self.focus)
            bg = C.FOCUS if focused else C.PANEL
            scr.rect(24, y, W - 25, y + 62, bg)
            if focused:
                scr.rect(24, y, 29, y + 62, C.FOCUS_EDGE)
            fg = C.TEXT if focused else C.TEXT_DIM
            art = self.ITEMS_ICON.get(label)
            tx = 56
            if art:
                D.icon(scr, 44, y + 19, art, fg, bg, scale=2)
                tx = 92
            D.text(scr, tx, y + 20, 24, label, fg, bg)
            y += 70


def _fit_px(s, max_px, size):
    """按像素宽度截断字符串（中文 18px/字，ASCII 9px），超宽用省略号。"""
    from . import draw as _D
    try:
        if _D.text_width(size, s) <= max_px:
            return s
    except Exception:
        return s[:max(1, max_px // size)]
    out = []
    w = 0
    for ch in s:
        try:
            cw = _D.text_width(size, ch)
        except Exception:
            cw = size
        if w + cw > max_px - size // 2:
            break
        out.append(ch)
        w += cw
    return "".join(out) + "…"


def _fmt_bytes(n):
    """字节数 -> 人读的 KB/MB；读不到返回 '-'。"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    if n >= 1048576.0:
        return "%.1fMB" % (n / 1048576.0)
    if n >= 1024.0:
        return "%.0fKB" % (n / 1024.0)
    return "%dB" % int(n)


def _iface_ip(name):
    """取网卡 IPv4（ioctl SIOCGIFADDR）；没有地址返回 ''。"""
    try:
        import fcntl
        import socket
        import struct
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            ifr = struct.pack("256s", name.encode("ascii", "ignore")[:15])
            return socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, ifr)[20:24])
        finally:
            s.close()
    except (OSError, IOError, ValueError, ImportError):
        return ""


def _default_gateway():
    """从 /proc/net/route 取默认网关 IPv4（没有返回 ''）。"""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                p = line.split()
                if len(p) >= 3 and p[1] == "00000000":
                    hx = p[2]
                    b = [int(hx[i:i + 2], 16) for i in (6, 4, 2, 0)]
                    return ".".join(str(x) for x in b)
    except (OSError, IOError, ValueError):
        pass
    return ""


def _ping_gateway(gw, count=2):
    """ping 网关，返回 (平均 ms 或 None, 丢包百分比 或 None, 说明)。"""
    import subprocess
    try:
        proc = subprocess.Popen(["ping", "-c", str(count), "-W", "1", gw],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out = proc.communicate(timeout=5)[0].decode("utf-8", "ignore")
    except Exception as e:
        return None, None, "ping 失败(%s)" % str(e)[:20]
    avg = None
    try:
        import re
        m = re.search(r"min/avg/max[^=]*=\s*([\d.]+)/([\d.]+)/([\d.]+)", out)
        if m:
            avg = float(m.group(2))
    except Exception:
        pass
    loss = None
    try:
        import re
        m = re.search(r"([\d.]+)%\s*packet loss", out)
        if m:
            loss = float(m.group(1))
    except Exception:
        pass
    if avg is None and loss is not None and loss >= 100:
        return None, loss, "超时"
    if avg is None:
        return None, loss, "失败"
    return avg, loss, ""


def eth_status(name="eth0"):
    """有线网卡真值：是否存在/连接/速率/MAC/IP/收发包。读不到就是 '-'，不编造。"""
    base = "/sys/class/net/" + name
    d = {"name": name, "exists": os.path.exists(base)}
    if not d["exists"]:
        return d

    def rd(f, default="-"):
        try:
            with open(base + "/" + f) as fh:
                return fh.read().strip()
        except (OSError, IOError):
            return default

    d["mac"] = rd("address")
    d["oper"] = rd("operstate")
    d["carrier"] = rd("carrier")
    d["speed"] = rd("speed")
    d["ip"] = _iface_ip(name)
    d["rx"] = d["tx"] = None
    try:
        with open("/proc/net/dev") as f:
            for line in f:
                if line.strip().startswith(name + ":"):
                    f2 = line.split(":")[1].split()
                    d["rx"] = int(f2[0])
                    d["tx"] = int(f2[8])
                    break
    except (OSError, IOError, ValueError, IndexError):
        pass
    d["up"] = (d["carrier"] == "1" or d["oper"] == "up")
    return d


class NetworkPage(Page):
    """网络页：**有线 eth0 + 无线 wlan0 的真状态** + WiFi 扫描/连接。

    2026-11-27 用户反馈"网线插着，WiFi 页却完全看不到有线"：WiFi 页改名为"网络"，
    顶部显示有线真实状态（连接/速率/IP/MAC/收发包），下面是无线状态和扫描列表。
    所有值都是真读（/sys、ioctl、/proc/net/dev、wpa_cli），读不到显示 "-"。

    按键：up/down 选网络；ok 连接/配对；left 断开；right 重扫；back 返回。
    """
    title = "网络"
    animated = True

    def __init__(self, app):
        Page.__init__(self, app)
        self.items = []
        self.focus = 0
        self.st = {}
        self.eth = {}
        self.msg = "right = 扫描 WiFi"
        self._t = 0.0
        self._scan_at = 0.0
        self.gw = ""            # 默认网关（真读 /proc/net/route）
        self.ping_txt = ""      # 网关 ping 结果（后台线程测）
        self._pinging = False
        self._rate_txt = ""     # 有线收发速率（由两次计数差算）
        self._rx_p = None

    def enter(self):
        self._refresh()
        try:
            wifi.start_scan()
        except Exception:
            pass
        self._scan_at = time.time()
        self.msg = "扫描中…"
        self._start_ping()

    def _start_ping(self):
        """后台线程 ping 网关（不阻塞界面）。"""
        if self._pinging:
            return
        self._pinging = True
        self.ping_txt = "测试中…"
        self.app.damage = None

        def _job():
            try:
                gw = _default_gateway()
                if not gw:
                    txt = "无默认网关"
                else:
                    avg, loss, note = _ping_gateway(gw, 2)
                    if avg is not None:
                        txt = "%.0fms" % avg
                        if loss:
                            txt += " 丢 %.0f%%" % loss
                    else:
                        txt = note or "超时"
                self.gw = gw
                self.ping_txt = txt
            except Exception as e:
                self.ping_txt = "失败(%s)" % str(e)[:16]
            finally:
                self._pinging = False
                try:
                    self.app.damage = None
                except Exception:
                    pass

        try:
            import threading
            threading.Thread(target=_job, daemon=True).start()
        except Exception:
            self._pinging = False

    def _upd_rates(self):
        """用 /proc/net/dev 的收发包计数差算有线实时速率。"""
        e = self.eth or {}
        if e.get("rx") is None:
            return
        now = time.time()
        prev = self._rx_p
        if prev is not None:
            dt = max(0.2, now - prev[2])
            rx = max(0, e["rx"] - prev[0]) / dt
            tx = max(0, e["tx"] - prev[1]) / dt
            self._rate_txt = "↓%s/s ↑%s/s" % (_fmt_bytes(rx), _fmt_bytes(tx))
        self._rx_p = (e["rx"], e["tx"], now)

    def _refresh(self):
        try:
            self.st = wifi.status()
        except Exception:
            self.st = {}
        try:
            self.eth = eth_status("eth0")
        except Exception:
            self.eth = {}
        try:
            self.items = wifi.scan_results()
        except Exception:
            self.items = []
        if self.items:
            self.focus = min(self.focus, len(self.items) - 1)

    def _cur_signal(self):
        ssid = (self.st or {}).get("ssid") or ""
        for item in self.items:
            if item[0] == ssid:
                return item[1]
        return None

    def hints(self):
        return {"back": ("返回", True), "ok": ("连接", bool(self.items)),
                "up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.items) - 1),
                "left": ("断开", True), "right": ("扫描", True)}

    def key(self, ev):
        app = self.app
        if ev.action == "long" and ev.key == "ok":
            self._start_ping()
            return True
        if ev.action == "click" and ev.key == "back":
            app.pop()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(len(self.items) - 1, self.focus + d))
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "right":
            try:
                wifi.start_scan()
            except Exception:
                pass
            self._scan_at = time.time()
            self.msg = "扫描中…（几秒后自动刷新）"
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "left":
            app.show_modal(ModalBox("断开 WiFi", "会断掉当前连接（若你正通过 WiFi SSH，请谨慎）",
                                    ("是", "否"), focus=1), self._on_disconnect)
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "ok" and self.items:
            self._connect()
            return True
        return False

    def _on_disconnect(self, ok):
        if ok:
            good, why = wifi.disconnect()
            self.app.toast(why, warning=not good)
            self._refresh()
            self.app.damage = None

    def _connect(self):
        app = self.app
        ssid, _sig, secure, saved = self.items[self.focus]
        if saved:
            good, why = wifi.connect_saved(ssid)
        elif not secure:
            good, why = wifi.connect_open(ssid)
        else:
            # 加密网络：进入屏上密码键盘输入密码（不再只能靠 WPS 按钮）
            app.push(WifiPwdPage(app, ssid))
            return
        self.msg = why
        app.toast(why, warning=not good)
        app.damage = None

    def tick(self, now):
        if now - self._t < 1.5:
            return
        self._t = now
        if self._scan_at and now - self._scan_at > 3.0:
            self._scan_at = 0.0
            self.msg = ""
        self._refresh()
        self._upd_rates()
        self.app.damage = None

    def draw(self, scr):
        e = self.eth or {}
        st = self.st or {}
        y = CONTENT_Y0 + 6
        # ---- 有线 ----
        if not e.get("exists", True):
            e_txt, e_col = "无网口", C.TEXT_OFF
        elif e.get("up"):
            spd = str(e.get("speed", "-"))
            e_txt = "● 已连接 %s" % ((spd + "M") if spd.isdigit() else "")
            e_col = C.TEXT
        else:
            e_txt, e_col = "○ 未连接（网线/对端）", C.TEXT_OFF
        D.text(scr, 16, y, 18, "有线 eth0", C.TEXT_DIM)
        D.text(scr, 116, y, 18, e_txt[:22], e_col)
        y += 28
        if e.get("exists"):
            D.text(scr, 16, y, 18, "IP %s" % ((str(e.get("ip") or "-"))[:16]), C.TEXT)
            D.text(scr, 264, y, 18, "MAC %s" % str(e.get("mac", "-"))[-11:], C.TEXT_OFF)
            y += 28
            if e.get("rx") is not None:
                if self._rate_txt:
                    D.text(scr, 16, y, 18, "速率 %s" % self._rate_txt, C.TEXT_DIM)
                else:
                    D.text(scr, 16, y, 18, "收 %s  发 %s" % (_fmt_bytes(e.get("rx")),
                                                           _fmt_bytes(e.get("tx"))), C.TEXT_DIM)
                y += 28
        y += 2
        scr.hline(16, W - 17, y, C.LINE)
        y += 8
        # ---- 无线 ----
        if st.get("ok"):
            w_state = str(st.get("state", "?"))[:16]
            w_col = C.TEXT if w_state.lower() in ("connected", "completed") else C.TEXT_DIM
        else:
            err = str(st.get("error") or "不可用")
            if "wpa_supplicant" in err:
                w_state = "未就绪（无 wpa_supplicant）"
            elif "wpa_cli" in err:
                w_state = "无 wpa_cli"
            else:
                w_state = err[:18]
            w_col = C.TEXT_OFF
        D.text(scr, 16, y, 18, "无线 wlan0", C.TEXT_DIM)
        D.text(scr, 116, y, 18, w_state, w_col)
        y += 28
        D.text(scr, 16, y, 18, "IP %s" % (str(st.get("ip") or "-")[:16]), C.TEXT)
        if st.get("ssid"):
            sig = self._cur_signal()
            tail = "SSID %s" % str(st["ssid"])[:10]
            if sig is not None:
                tail += " %ddB" % sig
            D.text(scr, 264, y, 18, tail[:18], C.TEXT_OFF)
        y += 28
        if self.gw or self.ping_txt:
            D.text(scr, 16, y, 18, "网关 %s  %s" % (self.gw or "-", self.ping_txt or "-"),
                   C.TEXT_DIM)
            y += 28
        y += 2
        scr.hline(16, W - 17, y, C.LINE)
        y += 8
        # ---- 扫描列表 ----
        if not self.items:
            D.text(scr, 16, y, 18, self.msg or "没有扫描结果（right 重扫）", C.TEXT_OFF, C.BG)
            return
        rows = max(3, (CONTENT_Y1 - y - 30) // 34)
        for i, (ssid, sig, secure, saved) in enumerate(self.items[:rows]):
            focused = (i == self.focus)
            bg = C.FOCUS if focused else C.BG
            scr.rect(8, y - 2, W - 9, y + 28, bg)
            mark = "*" if saved else ("锁" if secure else " ")
            D.text(scr, 14, y, 18, mark, C.TEXT_DIM, bg)
            D.text(scr, 30, y, 18, ssid[:15], C.TEXT if focused else C.TEXT_DIM, bg)
            D.text(scr, W - 92, y, 18, "%ddB" % sig, C.TEXT_OFF, bg)
            y += 34
        D.text(scr, 16, CONTENT_Y1 - 22, 16,
               ("* 已保存：ok 直连" if any(i[3] for i in self.items)
                else "ok=连接/配对  left=断开")[:28], C.TEXT_OFF, C.BG)


class WifiPwdPage(Page):
    """WiFi 密码输入页：屏上字符键盘（6 键操作），连接成功后自动返回网络页。

    按键：上下=换行，左右=选字符，ok=输入 / 连接，back=退格（空时返回）。
    """
    title = "WiFi密码"
    CHARS = ("0123456789"
             "abcdefghij"
             "klmnopqrst"
             "uvwxyzABCD"
             "EFGHIJKLMN"
             "OPQRSTUVWX"
             "YZ!@#$%^&*"
             "()-_=+[]{}"
             ".;:,.?/\\\"'~`|")
    COLS = 10

    def __init__(self, app, ssid, on_ok=None):
        Page.__init__(self, app)
        self.ssid = ssid
        self.text = ""
        self.msg = ""
        self.focus_row = 0
        self.focus_col = 0
        self.footer = 0          # 0=连接 1=取消
        self.on_ok = on_ok
        rows = []
        for i in range(0, len(self.CHARS), self.COLS):
            rows.append(self.CHARS[i:i + self.COLS])
        self.rows = rows          # focus_row == len(rows) 表示底部按钮行

    def hints(self):
        return {"back": ("退格/返回", True), "ok": ("输入/执行", True),
                "up": ("上移", True), "down": ("下移", True),
                "left": ("左移", True), "right": ("右移", True)}

    def _append(self, ch):
        if len(self.text) < 63:
            self.text += ch
            self.msg = ""
            self.app.damage = None

    def _connect(self):
        if not self.text:
            self.msg = "请输入密码"
            self.app.damage = None
            return
        if callable(self.on_ok):
            good, why = self.on_ok(self.text)
        else:
            good, why = wifi.connect_psk(self.ssid, self.text)
        self.msg = why
        self.app.toast(why, warning=not good)
        if good:
            self.app.pop()
        else:
            self.app.damage = None

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            if self.text:
                self.text = self.text[:-1]
                self.msg = ""
            else:
                app.pop()
            app.damage = None
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus_row = max(0, min(len(self.rows), self.focus_row + d))
            if self.focus_row < len(self.rows):
                self.focus_col = min(self.focus_col, len(self.rows[self.focus_row]) - 1)
            app.damage = None
            return True
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            if self.focus_row >= len(self.rows):
                self.footer = 1 - self.footer
            else:
                n = len(self.rows[self.focus_row])
                self.focus_col = (self.focus_col + (-1 if ev.key == "left" else 1)) % n
            app.damage = None
            return True
        if ev.action in ("click", "long") and ev.key == "ok":
            if self.focus_row >= len(self.rows):
                if self.footer == 0:
                    self._connect()
                else:
                    app.pop()
            else:
                self._append(self.rows[self.focus_row][self.focus_col])
            return True
        return False

    def draw(self, scr):
        y = CONTENT_Y0 + 10
        D.text(scr, 16, y, 18, "连接 %s" % self.ssid[:20], C.TEXT)
        y += 30
        pw = self.text if self.text else "（输入密码）"
        scr.rect(12, y, W - 13, y + 34, C.PANEL)
        D.text(scr, 20, y + 7, 16, pw[:38], C.TEXT if self.text else C.TEXT_OFF)
        y += 42
        for r, row in enumerate(self.rows):
            focused_row = (r == self.focus_row)
            for c, ch in enumerate(row):
                x = 14 + c * 45
                focused = focused_row and c == self.focus_col
                bg = C.FOCUS if focused else (C.PANEL if focused_row else C.BG)
                scr.rect(x, y, x + 41, y + 32, bg)
                D.text(scr, x + 12, y + 6, 18, ch, C.TEXT if focused else C.TEXT_DIM, bg)
            y += 36
        y += 4
        focused_footer = (self.focus_row >= len(self.rows))
        scr.rect(70, y, 210, y + 38, C.FOCUS if (focused_footer and self.footer == 0) else C.PANEL)
        D.text(scr, 116, y + 9, 18, "连接", C.TEXT)
        scr.rect(270, y, 410, y + 38, C.FOCUS if (focused_footer and self.footer == 1) else C.PANEL)
        D.text(scr, 316, y + 9, 18, "取消", C.TEXT)
        if self.msg:
            D.text(scr, 20, y + 50, 16, self.msg[:28], C.TEXT_OFF)


class GalleryPage(Page):
    """相册：**缩略图网格** + 全屏查看。

    2026-11-27 改版（用户要求）：
      * 图片搜集方式和音乐/小说一样——扫 /mnt/UDISK 整库（深度 4，跳过 gui/字体等目录），
        不再只认固定目录；
      * 列表从"文件名列表"换成 **3×3 缩略图网格**（146x146、中心裁剪）；
      * 缩略图由 C 小程序 imgthumb 生成（JPEG/PNG -> 原始 BGRA），生成结果**落盘缓存**，
        内存里只保留最多 18 张（约 1.5MB），**离开相册立即清空**——不进相册不占内存；
      * 大图解码/缩略图都在后台线程里做，界面不卡；ok 全屏查看，back 从查看退回网格。
    """
    title = "相册"
    EXTS = (".jpg", ".jpeg", ".png")
    VIDEO_EXTS = (".avi", ".mjpg", ".mjpeg")        # 能直接播（MJPEG AVI）
    OTHER_VIDEO = (".mp4", ".mov", ".mkv", ".h264", ".264")   # 认识但暂不支持解码
    EXE = "/mnt/UDISK/bin/imgview"
    EXE_SYS = "/usr/bin/imgview"
    PLAYER = "/mnt/UDISK/bin/mjpegplay"
    PLAYER_SYS = "/usr/bin/mjpegplay"
    PLAYER_CTRL = "/usr/bin/mjpegplay_ctrl"   # 带暂停/快进控制的新播放器（独立路径，避免被旧包覆盖）
    THUMB = "/mnt/UDISK/bin/imgthumb"
    THUMB_SYS = "/usr/bin/imgthumb"
    CACHE_DIR = "/mnt/UDISK/.thumb_cache"
    COLS = 4                  # 2026-11-27 优化：4×4 网格、缩略图 104x104
    ROWS = 4                  #   每屏 16 张；单张 104*104*4=43KB；缓存上限 20 张 ≈ 0.87MB
    CELL = 104
    PITCH_X = 112
    PITCH_Y = 132
    MARGIN_X = 12
    TOP = 34
    THUMB_MAX = 20            # 内存里最多缓存几张缩略图（20*43KB ≈ 0.87MB）

    def __init__(self, app):
        Page.__init__(self, app)
        self.items = []
        self.focus = 0
        self.page_start = 0
        self.mode = "grid"
        self._thumbs = {}          # idx -> bytes（146*146*4）
        self._order = []           # LRU 顺序
        self._thread = None
        self._alive = False
        self._viewer = None
        self._aud = None
        self._del = None            # 旧的自绘确认框（已改用 App.modal）
        self._pending_del = None    # 待删除：{path,name}
        self._ok_t = 0.0            # ok 按下时间（相册删除用独立长按阈值）
        self._ok_long = False
        self._paused = False
        self._seek_muted = False
        self._err = ""

    # ---------- 扫描（同音乐/小说：整库扫） ----------
    def _scan(self):
        try:
            from .pages_novel import LIB_DIRS, SKIP_DIRS
        except Exception:
            LIB_DIRS, SKIP_DIRS = ["/mnt/UDISK"], ()
        out, seen = [], set()
        for base in LIB_DIRS:
            if not os.path.isdir(base):
                continue
            depth0 = base.rstrip("/").count("/")
            for root, dirs, files in os.walk(base):
                if root.count("/") - depth0 >= 4:
                    dirs[:] = []
                    continue
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
                for fn in sorted(files):
                    low = fn.lower()
                    if not (low.endswith(self.EXTS) or low.endswith(self.VIDEO_EXTS)
                            or low.endswith(self.OTHER_VIDEO)):
                        continue
                    full = os.path.join(root, fn)
                    if full in seen:
                        continue
                    seen.add(full)
                    try:
                        out.append((fn, os.path.getsize(full), full))
                    except OSError:
                        pass
        out.sort(key=lambda x: x[0].lower())
        return out[:300]

    # ---------- 缩略图 ----------
    def _exe(self):
        for p in (self.EXE_SYS, self.EXE):
            if os.path.exists(p):
                return p
        return ""

    def _thumb_exe(self):
        for p in (self.THUMB_SYS, self.THUMB):
            if os.path.exists(p):
                return p
        return ""

    @staticmethod
    def _avi_first_jpeg(path, max_jpeg=3 * 1024 * 1024):
        """从 MJPEG AVI 里取第一帧 JPEG（找不到返回 None）。"""
        try:
            with open(path, "rb") as f:
                head = f.read(1024 * 1024)
                if head[0:4] != b"RIFF" or head[8:12] != b"AVI ":
                    return None
                pos = head.find(b"movi")
                if pos < 0:
                    return None
                f.seek(pos + 4)
                while True:
                    hdr = f.read(8)
                    if len(hdr) < 8:
                        return None
                    cid, sz = hdr[0:4], int.from_bytes(hdr[4:8], "little")
                    if sz <= 0 or sz > max_jpeg:
                        return None
                    if cid[2:4] in (b"dc", b"db"):
                        data = f.read(sz)
                        if data[:2] == b"\xff\xd8":
                            return data
                        return None
                    f.seek(sz + (sz & 1), 1)
        except (OSError, IOError, ValueError):
            return None

    @staticmethod
    def _is_mjpeg_mp4(path):
        """record 出来的 MP4 是 MJPEG 编码（sample entry=mjpa），可以直接播放。"""
        try:
            with open(path, "rb") as f:
                head = f.read(2 * 1024 * 1024)
            return b"mjpa" in head or b"mjpg" in head
        except (OSError, IOError):
            return False

    def _video_first_jpeg(self, path):
        """视频首帧：MJPEG AVI 走 RIFF 解析；MJPEG-in-MP4 直接扫第一个 JPEG。"""
        low = path.lower()
        if low.endswith(self.VIDEO_EXTS):
            return self._avi_first_jpeg(path)
        if low.endswith(self.OTHER_VIDEO) and self._is_mjpeg_mp4(path):
            try:
                with open(path, "rb") as f:
                    data = f.read(3 * 1024 * 1024)
                i = data.find(b"\xff\xd8\xff")
                if i >= 0:
                    j = data.find(b"\xff\xd9", i)
                    if j > i:
                        return data[i:j + 2]
            except (OSError, IOError):
                pass
        return None

    def _is_video_like(self, name, path):
        """这个条目算不算"可播视频"（用于图标/播放标记）。"""
        low = name.lower()
        if low.endswith(self.VIDEO_EXTS):
            return True
        if low.endswith(self.OTHER_VIDEO):
            return self._is_mjpeg_mp4(path)
        return False

    def _video_duration(self, path):
        """视频时长（秒），AVI/MP4-MJPEG 都支持；解析失败返回 None。"""
        cache = getattr(self, "_durs", None)
        if cache is None:
            cache = self._durs = {}
        if path in cache:
            return cache[path]
        dur = None
        try:
            low = path.lower()
            if low.endswith(self.VIDEO_EXTS):
                with open(path, "rb") as f:
                    d = f.read(2 * 1024 * 1024)
                i = d.find(b"avih")
                if i >= 0:
                    p = i + 8
                    us = int.from_bytes(d[p:p + 4], "little")
                    frames = int.from_bytes(d[p + 16:p + 20], "little")
                    if us and frames:
                        dur = us * frames / 1e6
            else:
                with open(path, "rb") as f:
                    d = f.read(4 * 1024 * 1024)
                i = d.find(b"mvhd")
                if i >= 0:
                    ver = d[i + 8]
                    if ver == 1:
                        ts = int.from_bytes(d[i + 28:i + 32], "big")
                        du = int.from_bytes(d[i + 32:i + 40], "big")
                    else:
                        ts = int.from_bytes(d[i + 20:i + 24], "big")
                        du = int.from_bytes(d[i + 24:i + 28], "big")
                    if ts:
                        dur = du / float(ts)
        except (OSError, IOError, ValueError):
            dur = None
        cache[path] = dur
        return dur

    def _fmt_dur(self, sec):
        if not sec or sec < 0:
            return ""
        sec = int(round(sec))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return ("%d:%02d:%02d" % (h, m, s)) if h else ("%d:%02d" % (m, s))


        """MP4 的分辨率/时长（仅给占位块显示用；解析失败返回 None）。"""
        cache = getattr(self, "_info", None)
        if cache is None:
            cache = self._info = {}
        if path in cache:
            return cache[path]
        info = None
        try:
            with open(path, "rb") as f:
                data = f.read(4 * 1024 * 1024)
            w = h = 0
            for fourcc in (b"avc1", b"hvc1", b"hev1", b"mp4v"):
                i = -1
                while True:
                    i = data.find(fourcc, i + 1)
                    if i < 0:
                        break
                    off = i + 4 + 8 + 16
                    cw = int.from_bytes(data[off:off + 2], "big")
                    chh = int.from_bytes(data[off + 2:off + 4], "big")
                    if 16 <= cw <= 8192 and 16 <= chh <= 8192:
                        w, h = cw, chh
                        break
                if w and h:
                    break
            dur = 0.0
            i = data.find(b"mvhd")
            if i > 0:
                ts = int.from_bytes(data[i + 4 + 12:i + 4 + 16], "big")
                du = int.from_bytes(data[i + 4 + 16:i + 4 + 20], "big")
                if ts:
                    dur = du / float(ts)
            if w and h:
                info = (w, h, dur)
        except (OSError, IOError, ValueError):
            info = None
        cache[path] = info
        return info

    def _cache_path(self, full):
        import hashlib
        try:
            st = os.stat(full)
            key = "%s|%d|%d|%d" % (full, st.st_size, int(st.st_mtime), self.CELL)
        except OSError:
            key = "%s|%d" % (full, self.CELL)
        return os.path.join(self.CACHE_DIR, hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".raw")

    def _remember(self, idx, data):
        self._thumbs[idx] = data
        try:
            self._order.remove(idx)
        except ValueError:
            pass
        self._order.append(idx)
        while len(self._order) > self.THUMB_MAX:
            old = self._order.pop(0)
            if old != idx:
                self._thumbs.pop(old, None)

    def _thumb_worker(self, exe):
        import subprocess
        while self._alive:
            try:
                idx = self._note.pop(0)
            except (AttributeError, IndexError):
                # ★不要退出线程：用户左右翻页会往队列里追加新 idx，
                # 线程一退出，后加的缩略图就永远停在"加载中"。
                if not self._alive:
                    break
                time.sleep(0.05)
                continue
            if idx in self._thumbs:
                continue
            try:
                path = self.items[idx][2]
                low = path.lower()
                is_v = self._is_video_like(low, path)
                if not (low.endswith(self.EXTS) or is_v):
                    continue                    # 非 MJPEG 的 MP4 等：画信息占位块
                cp = self._cache_path(path)
                need = self.CELL * self.CELL * 4
                data = None
                try:
                    if os.path.getsize(cp) == need:
                        with open(cp, "rb") as f:
                            data = f.read()
                        # ★校验：缩略图 BGRA 的 A 一定是 255；被写坏/写一半的缓存
                        # 会表现为相册里某些格子变黑，这里直接丢掉重新生成。
                        if len(data) != need or data[3] != 255 or data[-1] != 255:
                            data = None
                            try:
                                os.unlink(cp)
                            except OSError:
                                pass
                except OSError:
                    data = None
                if data is None:
                    os.makedirs(self.CACHE_DIR, exist_ok=True)
                    # ★唯一临时名（与空闲预取线程区分），避免两个进程写同一临时文件
                    tmp = "%s.%d.tmp" % (cp, os.getpid())
                    src = path
                    tmp_jpg = None
                    if is_v:
                        # 视频：先抽出第一帧 JPEG，再交给 imgthumb
                        jpg = self._video_first_jpeg(path)
                        if not jpg:
                            continue
                        tmp_jpg = "%s.%d.jpg" % (cp, os.getpid())
                        with open(tmp_jpg, "wb") as jf:
                            jf.write(jpg)
                        src = tmp_jpg
                    proc = subprocess.Popen([exe, src, tmp, str(self.CELL)],
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
                    try:
                        proc.wait(timeout=25)
                    except Exception:
                        proc.kill()
                        proc.wait()
                    if proc.returncode == 0 and os.path.exists(tmp) and \
                            os.path.getsize(tmp) == need:
                        try:
                            os.replace(tmp, cp)
                        except OSError:
                            pass
                        with open(cp, "rb") as f:
                            data = f.read()
                    else:
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                if data and len(data) == need and data[3] == 255:
                    self._remember(idx, data)
                    if self._alive and self._del is None and \
                            abs(idx - self.focus) <= self.COLS * self.ROWS:
                        try:
                            self.app.damage = None
                        except Exception:
                            pass
            except Exception as e:
                self._err = str(e)[:30]

    def _build_note(self):
        """生成队列：当前屏 9 张优先，然后剩余所有。"""
        visible = []
        for r in range(self.ROWS):
            for c in range(self.COLS):
                idx = self.page_start + r * self.COLS + c
                if idx < len(self.items):
                    visible.append(idx)
        rest = [i for i in range(len(self.items)) if i not in visible]
        return visible + rest

    def _start_thread(self):
        exe = self._thumb_exe()
        if not exe:
            return
        self._stop_thread()
        self._note = self._build_note()
        self._alive = True
        try:
            import threading
            self._thread = threading.Thread(target=self._thumb_worker, args=(exe,), daemon=True)
            self._thread.start()
        except Exception:
            self._alive = False

    def _stop_thread(self):
        self._alive = False
        self._thread = None

    # ---------- 生命周期 ----------
    def enter(self):
        self._stop_viewer()
        try:
            from . import thumbprefetch
            thumbprefetch.set_busy(True)     # 相册前台：暂停空闲预取，别抢缓存/CPU
        except Exception:
            pass
        self._cache_cleanup_once()
        self.items = self._scan()
        self.focus = 0
        self.page_start = 0
        self.mode = "grid"
        self._thumbs = {}
        self._order = []
        self._alive = False
        if getattr(self.app.scr, "mode", "") == "offscreen":
            return                       # host 离屏：只画占位，不跑 ARM 小程序
        if not self.items:
            self.app.toast("没有找到图片（jpg/png）", warning=True)
            return
        if not self._thumb_exe():
            self.app.toast("缺少缩略图工具 imgthumb", warning=True)
        self._start_thread()
        self.app.damage = None

    def leave(self):
        self._stop_thread()
        self._stop_viewer()
        try:
            from . import thumbprefetch
            thumbprefetch.set_busy(False)
        except Exception:
            pass
        self._thumbs = {}               # ★离开相册释放缩略图内存
        self._order = []
        self.app.screen_taken = False
        self.app.damage = None

    def trim_memory(self):
        """内存看门狗调用：丢掉缩略图缓存（只影响下次重画的加载时间）。"""
        self._thumbs = {}
        self._order = []
        self._stop_thread()

    # ---------- 全屏查看 ----------
    def tick(self, now):
        # 视频播放器若自己退出（解码失败/被杀），别让界面停在"接管"状态
        if self.mode == "video" and self._viewer is not None and self._viewer.poll() is not None:
            self._viewer = None
            a = getattr(self, "_aud", None)
            self._aud = None
            if a is not None:
                try:
                    a.terminate()
                except Exception:
                    pass
            self.app.screen_taken = False
            self.mode = "grid"
            self.app.damage = None

    def _cache_cleanup_once(self):
        """进相册时后台清一次缩略图缓存：30 天前的、以及超过 800 张后最旧的。

        缓存目录 .thumb_cache 会随着照片/视频增加无限长；磁盘紧张时先从这里省。
        """
        if getattr(GalleryPage, "_cache_cleaned", False):
            return
        GalleryPage._cache_cleaned = True
        cache_dir = self.CACHE_DIR

        def job():
            import glob as _glob
            import time as _tm
            try:
                files = _glob.glob(os.path.join(cache_dir, "*.raw"))
                files += _glob.glob(os.path.join(cache_dir, "*.tmp"))
                now = _tm.time()
                keep = []
                for f in files:
                    try:
                        stt = os.stat(f)
                    except OSError:
                        continue
                    if now - stt.st_mtime > 30 * 86400:
                        try:
                            os.unlink(f)
                        except OSError:
                            pass
                    else:
                        keep.append((stt.st_mtime, f))
                if len(keep) > 800:
                    keep.sort()
                    for _m, f in keep[:len(keep) - 800]:
                        try:
                            os.unlink(f)
                        except OSError:
                            pass
            except Exception:
                pass

        try:
            import threading as _th
            _th.Thread(target=job, daemon=True).start()
        except Exception:
            pass

    def _stop_viewer(self):
        p = self._viewer
        self._viewer = None
        if p is not None:
            try:
                p.kill()
                p.wait(timeout=2)
            except Exception:
                pass
        a = getattr(self, "_aud", None)
        self._aud = None
        if a is not None:
            try:
                a.terminate()
                a.wait(timeout=1)
            except Exception:
                try:
                    a.kill()
                except Exception:
                    pass
        self._paused = False
        self._seek_muted = False

    def _video_vol(self, d):
        app = self.app
        try:
            v = int(app.cfg.get("spk_vol", "75"))
        except (TypeError, ValueError):
            v = 75
        v = max(0, min(100, v + d * 10))
        app.cfg["spk_vol"] = str(v)
        save_cfg(app)
        apply_cfg(app, "spk_vol", str(v))
        app.toast("音量 %d%%" % v)

    def _send_player(self, data):
        p = self._viewer
        try:
            if p is not None and p.stdin is not None:
                p.stdin.write(data)
                p.stdin.flush()
        except (OSError, IOError, ValueError):
            pass

    def _aud_pause(self, paused):
        a = getattr(self, "_aud", None)
        if a is None:
            return
        try:
            if a.poll() is None:
                os.kill(a.pid, signal.SIGSTOP if paused else signal.SIGCONT)
        except OSError:
            pass

    def _mute_audio(self, msg=""):
        if getattr(self, "_seek_muted", False):
            return
        a = getattr(self, "_aud", None)
        if a is None:
            return
        self._seek_muted = True
        self._aud = None
        try:
            a.terminate()
        except OSError:
            pass
        if msg:
            self.app.toast(msg)

    def _on_delete_confirm(self, ok):
        d = getattr(self, "_pending_del", None)
        self._pending_del = None
        if ok and d:
            self._delete_item(d["path"], d.get("name", ""))
        # 取消：App.close_modal 已把背景还原并安排好刷新，这里不要再整页重绘

    def _delete_item(self, path, name=""):
        ok = False
        try:
            cp = self._cache_path(path)
        except Exception:
            cp = ""
        try:
            if os.path.exists(path):
                os.unlink(path)
                ok = True
            for side in (cp, path[:-4] + ".aud", path[:-4] + ".wav"):
                if side:
                    try:
                        os.unlink(side)
                    except OSError:
                        pass
        except OSError:
            ok = False
        for attr in ("_durs", "_infos", "_mp4cache"):
            c = getattr(self, attr, None)
            if isinstance(c, dict):
                c.pop(path, None)
        self.app.toast(("已删除 %s" % name) if ok else ("删除失败：%s" % name),
                       warning=not ok)
        self.app.damage = None
        self._reload()

    def _reload(self):
        self._stop_viewer()
        self.items = self._scan()
        self.mode = "grid"
        self._thumbs = {}
        self._order = []
        n = len(self.items)
        self.focus = min(self.focus, max(0, n - 1)) if n else 0
        per = self.COLS * self.ROWS
        if n:
            self.page_start = min(self.page_start, ((n - 1) // per) * per)
        else:
            self.page_start = 0
        self.app.damage = None
        if getattr(self.app.scr, "mode", "") == "offscreen":
            return
        if not self.items:
            self.app.toast("相册已空", warning=True)
            return
        self._start_thread()

    def _player_exe(self):
        # 优先镜像里的新播放器（带暂停/快进控制）；UDISK 老副本只作兜底
        for p in (self.PLAYER_CTRL, self.PLAYER_SYS, self.PLAYER):
            if os.path.exists(p):
                return p
        return ""

    def _play_video(self):
        """MJPEG AVI 用 mjpegplay 接管屏幕播放；MP4 等给出明确提示。"""
        import subprocess
        name = self.items[self.focus][0].lower()
        path = self.items[self.focus][2]
        if name.endswith(self.OTHER_VIDEO) and not self._is_mjpeg_mp4(path):
            self.app.toast("这个 MP4 是 H.264，暂不支持播放", warning=True)
            return
        exe = self._player_exe()
        if not exe:
            self.app.toast("缺少视频播放器（mjpegplay）", warning=True)
            return
        self._stop_viewer()
        self._paused = False
        self._seek_muted = False
        try:
            self._viewer = subprocess.Popen([exe, path],
                                            stdin=subprocess.PIPE,
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
        except OSError as e:
            self.app.toast("播放器起不来：%s" % e, warning=True)
            return
        # 2026-11-29：录像现在带声音，.avi 旁边有同名 .aud（RIFF/WAV 数据；
        # 用非 .wav 后缀避免被"音乐"页当成歌曲列出）。播放时同步起声。
        base = path[:-4]
        aud = None
        for cand in (base + ".aud", base + ".wav"):
            if os.path.exists(cand):
                aud = cand
                break
        if aud is None:
            # 新录像：声音已经封装在 AVI 里（单文件），播放前抽到 /tmp 再播
            try:
                from . import avimerge
                tmpwav = "/tmp/rec_play_audio.wav"
                if avimerge.extract_audio_wav(path, tmpwav):
                    aud = tmpwav
            except Exception:
                aud = None
        if aud:
            try:
                self._aud = subprocess.Popen(["/usr/bin/aplay", "-q", aud],
                                             stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
            except OSError:
                self._aud = None
        self.app.screen_taken = True
        self.mode = "video"

    def _exit_video(self):
        self._stop_viewer()
        self.app.screen_taken = False
        self.mode = "grid"
        self.app.damage = None

    def _enter_view(self):
        import subprocess
        exe = self._exe()
        if not exe:
            self.app.toast("缺少图片查看器（imgview）", warning=True)
            return
        if not self.items:
            return
        self._stop_viewer()
        try:
            self._viewer = subprocess.Popen([exe, self.items[self.focus][2]],
                                            stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
        except OSError as e:
            self.app.toast("查看器起不来：%s" % e, warning=True)
            return
        self.app.screen_taken = True
        self.mode = "view"

    def _exit_view(self):
        self._stop_viewer()
        self.app.screen_taken = False
        self.mode = "grid"
        self.app.damage = None

    # ---------- 交互 ----------
    def hints(self):
        if self._del is not None:
            return {"back": ("取消", True), "ok": ("确认", True),
                    "left": ("选择", True), "right": ("选择", True),
                    "up": ("—", False), "down": ("—", False)}
        if self.mode == "video":
            return {"back": ("停止", True), "ok": ("暂停/继续" if not self._paused else "继续", True),
                    "left": ("-5秒", True), "right": ("+5秒", True),
                    "up": ("—", False), "down": ("—", False)}
        if self.mode == "view":
            return {"back": ("返回列表", True), "ok": ("—", False),
                    "up": ("上一张", True), "down": ("下一张", True),
                    "left": ("上一张", True), "right": ("下一张", True)}
        if self.mode == "video":
            return {"back": ("停止", True), "ok": ("—", False),
                    "up": ("—", False), "down": ("—", False),
                    "left": ("—", False), "right": ("—", False)}
        return {"back": ("返回", True), "ok": ("打开", bool(self.items)),
                "up": ("上一行", self.focus >= self.COLS),
                "down": ("下一行", self.focus + self.COLS < len(self.items)),
                "left": ("上一张", self.focus > 0),
                "right": ("下一张", self.focus < len(self.items) - 1)}

    def _move(self, delta):
        if not self.items:
            return
        self.focus = max(0, min(len(self.items) - 1, self.focus + delta))
        while self.focus < self.page_start:
            self.page_start -= self.COLS * self.ROWS
        while self.focus >= self.page_start + self.COLS * self.ROWS:
            self.page_start += self.COLS * self.ROWS
        self.page_start = max(0, self.page_start)
        # 新可见的缩略图优先生成（线程每轮从 self._note 头部取）
        try:
            vis = self._build_note()[:self.COLS * self.ROWS]
            rest = [x for x in getattr(self, "_note", []) if x not in vis]
            self._note = vis + rest
        except Exception:
            pass
        # 兜底：线程若因异常退出，翻页时重新拉起（否则新页永远是占位"加载中"）
        try:
            th = getattr(self, "_thread", None)
            if getattr(self, "_alive", False) and (th is None or not th.is_alive()):
                self._start_thread()
        except Exception:
            pass
        self.app.damage = None

    def key(self, ev):
        app = self.app
        if self._del is not None:
            # 只认 click：一次按键会同时产生 press+click，两个都处理会翻两次（“是”又变回“否”）
            if ev.action == "click" and ev.key in ("left", "right"):
                self._del["yes"] = not self._del.get("yes", False)
                gx, gy, gw, gh = self._dlg_geom()
                by = gy + 106
                app.damage = [(gx + gw // 2 - 120, by, gx + gw // 2 + 120, by + 32)]
                return True
            if ev.action == "click" and ev.key == "ok":
                if self._del.get("yes"):
                    self._do_delete()
                else:
                    self._del = None
                    app.damage = None
                return True
            if ev.action == "click" and ev.key == "back":
                self._del = None
                app.damage = None
                return True
            return True                 # 确认框里吞掉其它键
        # 相册网格的"删除"长按用**独立阈值**（650ms），比全局 450ms 长：
        # 全局 long 450ms 只记一下，真正判断在松手时；避免"碰一下就进删除框"。
        if self.mode == "grid" and self._del is None and ev.key == "ok" and ev.action in (
                "press", "long", "release"):
            if ev.action == "press":
                self._ok_t = time.time()
                self._ok_long = False
                return True
            if ev.action == "long":
                self._ok_long = True
                return True
            if ev.action == "release":
                held = (time.time() - self._ok_t) if self._ok_t else 0.0
                self._ok_t = 0.0
                long_fired = self._ok_long
                self._ok_long = False
                if long_fired and self.items:
                    if held >= 0.65:
                        it = self.items[self.focus]
                        self._pending_del = {"path": it[2], "name": it[0]}
                        from .widgets import ModalBox
                        app.show_modal(ModalBox("删除文件", str(it[0])[:20],
                                                ("是", "否"), focus=1),
                                       self._on_delete_confirm)
                    else:
                        self._open_focused()
                    return True
                return False
        if self.mode == "video":
            if ev.action == "long" and ev.key == "back":
                self._exit_video()
                app.pop()               # 长按 back：停止并直接退出相册
                return True
            if ev.action == "click" and ev.key == "back":
                self._exit_video()
                return True
            if ev.action in ("click", "long") and ev.key == "ok":
                self._paused = not self._paused
                self._send_player(b"p")
                self._aud_pause(self._paused)
                app.damage = None
                return True
            if ev.action == "long" and ev.key in ("left", "right"):
                self._video_vol(-1 if ev.key == "left" else 1)
                return True
            if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
                self._send_player(b"l" if ev.key == "left" else b"r")
                self._mute_audio("快退/快进：声音已关闭")
                return True
            return False
        if self.mode == "view":
            if ev.action == "long" and ev.key == "back":
                self._exit_view()
                app.pop()               # 长按 back：直接退出相册
                return True
            if ev.action == "click" and ev.key == "back":
                self._exit_view()
                return True
            if ev.action in ("press", "repeat") and ev.key in ("left", "up", "right", "down"):
                if len(self.items) > 1:
                    self._move(-1 if ev.key in ("left", "up") else 1)
                    self._enter_view()
                return True
            return False
        if ev.action in ("click", "long") and ev.key == "back":
            app.pop()
            return True
        if ev.action == "click" and ev.key == "ok":
            self._open_focused()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            self._move(-1 if ev.key == "left" else 1)
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            self._move(-self.COLS if ev.key == "up" else self.COLS)
            return True
        return False

    def _open_focused(self):
        if not self.items:
            return
        name = self.items[self.focus][0].lower()
        path = self.items[self.focus][2]
        if name.endswith(self.VIDEO_EXTS) or name.endswith(self.OTHER_VIDEO):
            self._play_video()
        else:
            self._enter_view()

    # ---------- 绘制 ----------
    def _dlg_geom(self):
        bw, bh = 400, 168
        x0 = (W - bw) // 2
        y0 = CONTENT_Y0 + (CONTENT_Y1 - CONTENT_Y0 - bh) // 2
        return x0, y0, bw, bh

    def _dlg_rect(self):
        x0, y0, bw, bh = self._dlg_geom()
        return (x0 - 6, y0 - 6, x0 + bw + 5, y0 + bh + 5)

    def _draw_confirm(self, scr):
        """只画删除确认框（局部刷新用：不动后面的相册网格）。"""
        x0, y0, bw, bh = self._dlg_geom()
        scr.dim((x0 - 6, y0 - 6, x0 + bw + 5, y0 + bh + 5), 1)
        scr.rect(x0, y0, x0 + bw - 1, y0 + bh - 1, C.PANEL_HI)
        scr.rect(x0, y0, x0 + bw - 1, y0 + 34, C.PANEL)
        D.text_center(scr, W // 2, y0 + 8, 16, "删除文件", C.TEXT)
        D.text_center(scr, W // 2, y0 + 46, 16,
                      str(self._del.get("name", ""))[:24], C.TEXT_DIM)
        D.text_center(scr, W // 2, y0 + 74, 16, "不可恢复，确定删除？", C.TEXT_OFF)
        yes = bool(self._del.get("yes"))
        by = y0 + 106
        scr.rect(W // 2 - 120, by, W // 2 - 20, by + 32, C.PANEL if yes else C.FOCUS)
        D.text_center(scr, W // 2 - 70, by + 7, 16, "否", C.TEXT_DIM if yes else C.TEXT)
        scr.rect(W // 2 + 20, by, W // 2 + 120, by + 32, C.FOCUS if yes else C.PANEL)
        D.text_center(scr, W // 2 + 70, by + 7, 16, "是", C.TEXT if yes else C.TEXT_DIM)
        D.text_center(scr, W // 2, y0 + bh - 22, 12,
                      "←/→ 选择 · ok 确认 · back 取消", C.TEXT_OFF)

    def redraw(self, scr, rect):
        if self._del is not None:
            self._draw_confirm(scr)
            return
        self.draw(scr)

    def _cell_xy(self, idx):
        rel = idx - self.page_start
        r, c = divmod(rel, self.COLS)
        return (self.MARGIN_X + c * self.PITCH_X, CONTENT_Y0 + self.TOP + r * self.PITCH_Y)

    def draw(self, scr):
        if self.mode in ("view", "video"):
            return
        if not self.items:
            D.text(scr, 20, CONTENT_Y0 + 16, 16, "没有找到图片", C.TEXT_OFF)
            D.text(scr, 20, CONTENT_Y0 + 46, 16, "把 jpg/png 放到 /mnt/UDISK 下",
                   C.TEXT_DIM)
            return
        total = len(self.items)
        pages = max(1, (total + self.COLS * self.ROWS - 1) // (self.COLS * self.ROWS))
        cur_page = self.page_start // (self.COLS * self.ROWS) + 1
        vis = [i for i in range(self.page_start,
                                min(total, self.page_start + self.COLS * self.ROWS))]
        ready = sum(1 for i in vis if i in self._thumbs)
        _hdr = "共 %d 张 · %d/%d 页" % (total, cur_page, pages)
        if ready < len(vis):
            _hdr += " · 生成中 %d/%d" % (ready, len(vis))
        D.text(scr, 10, CONTENT_Y0 + 6, 16, _hdr[:30], C.TEXT_DIM)
        for idx in range(self.page_start, min(total, self.page_start + self.COLS * self.ROWS)):
            x, y = self._cell_xy(idx)
            focused = (idx == self.focus)
            data = self._thumbs.get(idx)
            if data:
                for r in range(self.CELL):
                    scr.put_row(y + r, x, data[r * self.CELL * 4:(r + 1) * self.CELL * 4])
                low0 = self.items[idx][0].lower()
                if self._is_video_like(low0, self.items[idx][2]):
                    # 视频：左上角叠一个播放标记
                    scr.rect(x + 2, y + 2, x + 17, y + 17, C.BLACK)
                    D.text(scr, x + 5, y + 3, 16, "▶", C.TEXT, C.BLACK)
                    # 左下角显示时长
                    dtxt = self._fmt_dur(self._video_duration(self.items[idx][2]))
                    if dtxt:
                        wpx = 8 * len(dtxt) + 8
                        scr.rect(x + 3, y + self.CELL - 21, x + 2 + wpx,
                                 y + self.CELL - 3, C.BLACK)
                        D.text(scr, x + 6, y + self.CELL - 19, 16, dtxt,
                               C.TEXT, C.BLACK)
            else:
                scr.rect(x, y, x + self.CELL - 1, y + self.CELL - 1, C.PANEL_HI)
                low = self.items[idx][0].lower()
                is_video = self._is_video_like(low, self.items[idx][2])
                if is_video:
                    D.text_center(scr, x + self.CELL // 2, y + self.CELL // 2 - 16, 24,
                                  "▶", C.TEXT)
                    tip = "视频"
                    if low.endswith(self.OTHER_VIDEO) and not self._is_mjpeg_mp4(self.items[idx][2]):
                        tip = "MP4"
                        info = self._mp4_info(self.items[idx][2])
                        if info:
                            tip = "%dx%d" % (info[0], info[1])
                    D.text_center(scr, x + self.CELL // 2, y + self.CELL // 2 + 10, 16,
                                  tip[:10], C.TEXT_OFF)
                else:
                    D.text_center(scr, x + self.CELL // 2, y + self.CELL // 2 - 8, 16,
                                  "…", C.TEXT_OFF)
            if focused:
                scr.rect(x - 2, y - 2, x + self.CELL + 1, y - 1, C.FOCUS_EDGE)
                scr.rect(x - 2, y + self.CELL, x + self.CELL + 1, y + self.CELL + 1, C.FOCUS_EDGE)
                scr.rect(x - 2, y - 2, x - 1, y + self.CELL + 1, C.FOCUS_EDGE)
                scr.rect(x + self.CELL, y - 2, x + self.CELL + 1, y + self.CELL + 1, C.FOCUS_EDGE)
            name = self.items[idx][0]
            try:
                name = _fit_px(name, self.CELL, 16)
            except Exception:
                name = name[:12]
            D.text(scr, x, y + self.CELL + 2, 16, name, C.TEXT if focused else C.TEXT_DIM)
        if self._del is not None:
            self._draw_confirm(scr)


class CameraPage(Page):
    """相机页：**只做实时预览** + 真实出帧角标（为以后 NPU 看视角打基础）。

    进页面开流、back 停流；不接录像/拍照（2026-09-19 下线）。画面从 fb0 的透明洞里
    透出来，我们只叠一个 fps 角标；数字来自 VIN 计数，读不到就写 "—"（不编造）。
    """
    title = "相机"
    animated = True
    # 2026-11-28：功能轮盘（左右切换，ok 执行当前功能）
    MODES = ("重启预览", "拍照", "录像")

    def __init__(self, app):
        Page.__init__(self, app)
        self._fps = None
        self._t = 0.0
        self._nodes = {}
        self.mode_i = 0
        # 分辨率选择（上下键改变，ok 才应用；相机/录像各自独立）
        self.sel_res = {"重启预览": None, "拍照": None}
        self.sel_scale = 1
        self._busy_txt = ""
        self._resume_ts = 0.0
        self._rec_proc = None
        self._rec_t0 = 0.0
        self._rec_path = ""
        self._rec_tick_ts = 0.0
        self._aud_proc = None
        self._mux_note = None

    def enter(self):
        # 进相机页自动开预览；back 离开时 leave() 停流（2026-11-22 恢复）
        app = self.app
        app.state["mode"] = "camera"
        app.state["mode_label"] = "相机"
        # 设置里的"预览分辨率"在这里才生效（改设置不重启预览）
        try:
            w, h = [int(x) for x in str(app.cfg.get("cam_res", "360x640")).lower().split("x")]
            if app.preview is not None:
                app.preview.cfg["capture_w"], app.preview.cfg["capture_h"] = w, h
                from .preview import fit_rect
                app.preview.set_rect(fit_rect((0, CONTENT_Y0, W - 1, CONTENT_Y1), w, h))
        except (ValueError, TypeError):
            pass
        # 选择项从配置来（相机/录像独立）
        try:
            pr = str(app.cfg.get("photo_res", app.cfg.get("cam_res", "360x640")))
            pw, ph = [int(x) for x in pr.lower().split("x")]
        except (ValueError, TypeError):
            pw, ph = 360, 640
        try:
            vw, vh = [int(x) for x in str(app.cfg.get("cam_res", "360x640")).lower().split("x")]
                # 占位，下面按模式重算
        except (ValueError, TypeError):
            vw, vh = 360, 640
        self.sel_res["重启预览"] = (vw, vh)
        self.sel_res["拍照"] = (pw, ph)
        try:
            self.sel_scale = int(app.cfg.get("video_scale", "2"))
        except (ValueError, TypeError):
            self.sel_scale = 1
        if self.sel_scale not in (1, 2, 3):
            self.sel_scale = 1
        app.preview_resume()
        self._t = 0.0
    def leave(self):
        if self.app.state.get("recording"):
            self._stop_record(silent=True)
        self.app.preview_suspend()

    def hints(self):
        if self.app.state.get("recording"):
            return {"back": ("停止", False), "ok": ("停止录像", True),
                    "up": ("—", False), "down": ("—", False),
                    "left": ("—", False), "right": ("—", False)}
        m = self._cur_mode()
        ok_label = {"重启预览": "应用", "拍照": "拍照", "录像": "录像"}.get(m, m)
        ud = "画质" if m == "录像" else "分辨率"
        return {"back": ("停止预览", True), "ok": (ok_label, True),
                "up": (ud, True), "down": (ud, True),
                "left": ("切换", True), "right": ("切换", True)}

    # ---------- 录像（MJPEG 编码 + MP4 封装，设备上能直接回放） ----------
    REC_CONF = "/usr/bin/mpp_samples/sample_recorder.conf"
    REC_EXE = "/usr/bin/mpp_samples/sample_recorder"
    REC_DIR = "/mnt/UDISK/DCIM"

    def _next_rec_path(self):
        n = 1
        while True:
            p = "%s/rec-%04d.mp4" % (self.REC_DIR, n)
            if not os.path.exists(p):
                return p
            n += 1

    def _write_rec_conf(self, out_path):
        """读系统 sample_recorder.conf，改成 640x480@15 MJPEG、录到 out_path。"""
        try:
            with open(self.REC_CONF) as f:
                text = f.read()
        except (OSError, IOError):
            return False
        repl = {
            "recorder1_cap_width": "480",
            "recorder1_cap_height": "360",
            "recorder1_cap_frmrate": "10",
            "recorder1_cap_format": "\"nv21\"",
            "recorder1_vi_bufnum": "3",
            "recorder1_enc_type": "\"MJPEG\"",
            "recorder1_enc_width": "480",
            "recorder1_enc_height": "360",
            "recorder1_enc_frmrate": "10",
            "recorder1_enc_bitrate": "1200000",
            "recorder1_enc_rcmode": "0",
            "recorder1_rec_duration": "3600",
            "recorder1_rec_file_cnt": "2",
            "recorder1_rec_file": '"%s"' % out_path,
        }
        lines = []
        seen = set()
        for line in text.splitlines():
            m = re.match(r"^(\w+)\s*=", line)
            k = m.group(1) if m else None
            if k in repl:
                lines.append("%s = %s" % (k, repl[k]))
                seen.add(k)
            else:
                lines.append(line)
        for k, v in repl.items():
            if k not in seen:
                lines.append("%s = %s" % (k, v))
        try:
            with open("/tmp/rec_ui.conf", "w") as f:
                f.write("\n".join(lines) + "\n")
            return True
        except (OSError, IOError):
            return False

    def _audio_start(self, rec_path):
        """录像时用 arecord 录麦克风到同名 .aud（RIFF/WAV 数据，扩展名不占音乐库）。"""
        import subprocess
        self._audio_stop()
        aud = rec_path[:-4] + ".aud" if rec_path.lower().endswith(".avi") else rec_path + ".aud"
        try:
            self._aud_proc = subprocess.Popen(
                ["/usr/bin/arecord", "-D", "hw:0,0", "-q", "-t", "wav",
                 "-f", "S16_LE", "-r", "16000", "-c", "1", aud],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
        except OSError:
            self._aud_proc = None
            return
        try:
            with open("/proc/%d/oom_score_adj" % self._aud_proc.pid, "w") as f:
                f.write("400")
        except (OSError, IOError):
            pass

    def _audio_stop(self):
        p = self._aud_proc
        self._aud_proc = None
        if p is None:
            return
        try:
            if p.poll() is None:
                os.kill(p.pid, signal.SIGINT)
            p.wait(timeout=2)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    def _start_record(self):
        app = self.app
        if app.state.get("recording") or self._rec_proc is not None:
            return
        if app.preview_visible() and getattr(app.preview, "snapshot_capable", False):
            try:
                os.makedirs(self.REC_DIR, exist_ok=True)
            except OSError:
                pass
            n = 1
            while os.path.exists("%s/rec-%04d.avi" % (self.REC_DIR, n)):
                n += 1
            path = "%s/rec-%04d.avi" % (self.REC_DIR, n)
            try:
                with open("/tmp/preview_rec_path", "w") as f:
                    f.write(path + "\n")
                with open("/tmp/preview_rec_scale", "w") as f:
                    f.write("%d\n" % (self.sel_scale if self.sel_scale in (1, 2, 3) else 1))
                try:
                    os.unlink("/tmp/preview_rec.done")
                except OSError:
                    pass
                self._audio_start(path)          # 先开麦克风录音
                os.kill(app.preview.proc.pid, signal.SIGUSR2)
            except (OSError, IOError):
                self._audio_stop()
                app.toast("录像启动失败", warning=True)
                return
            self._rec_path = path
            self._rec_t0 = time.time()
            app.rec_start = self._rec_t0          # 状态栏"已录时长"靠它更新
            self._rec_tick_ts = 0.0
            self._rec_proc = None
            app.state["recording"] = True
            app.state["recording_live"] = True
            app.state["rec_path"] = path
            app.damage = None
            try:
                app.toast("开始录像（预览中，再按 ok 停止）")
                app.draw(); app.flush()
            except Exception:
                pass
            return
        app.state["recording_live"] = False
        if not os.path.exists(self.REC_EXE) or not os.path.exists(self.REC_CONF):
            app.toast("缺少录像程序（mpp_samples）", warning=True)
            return
        if not os.path.exists("/dev/video0"):
            app.toast("相机没就绪，无法录像", warning=True)
            return
        try:
            os.makedirs(self.REC_DIR, exist_ok=True)
        except OSError:
            pass
        path = self._next_rec_path()
        if not self._write_rec_conf(path):
            app.toast("写录像配置失败", warning=True)
            return

        def _avail():
            try:
                return int([l for l in open("/proc/meminfo")
                            if l.startswith("MemAvailable:")][0].split()[1])
            except Exception:
                return 0

        # 先停预览再查内存：预览本身占几 MB，顺序反了会误判"内存不足"
        was_on = bool(app.preview_on)
        if was_on:
            app.preview_suspend()
            time.sleep(0.15)
        # 掉页缓存，把可用内存拉高（UDISK 缓存可回收）
        try:
            with open("/proc/sys/vm/drop_caches", "w") as f:
                f.write("3\n")
        except (OSError, IOError):
            pass
        avail = _avail()
        if avail and avail < 10000:
            app.toast("内存不足（%dKB），无法录像" % avail, warning=True)
            if was_on and app.preview is not None:
                app.preview_resume()
            return
        log = open("/tmp/rec_ui.log", "ab")
        try:
            self._rec_proc = subprocess.Popen(
                [self.REC_EXE, "-path", "/tmp/rec_ui.conf"],
                cwd=os.path.dirname(self.REC_EXE),
                stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                start_new_session=True)
        except OSError as e:
            app.toast("录像起不来：%s" % e, warning=True)
            if was_on and app.preview is not None:
                app.preview_resume()
            return
        finally:
            try:
                log.close()
            except Exception:
                pass
        # 录像进程 oom_score 调高：真要 OOM 先牺牲它，别杀 dropbear/GUI
        try:
            with open("/proc/%d/oom_score_adj" % self._rec_proc.pid, "w") as f:
                f.write("500")
        except (OSError, IOError):
            pass
        self._rec_path = path
        self._rec_t0 = time.time()
        self._rec_tick_ts = 0.0
        app.state["recording"] = True
        app.state["rec_path"] = path
        self._hole = None
        app.damage = None
        try:
            app.toast("开始录像（再按 ok 停止）")
            app.draw(); app.flush()
        except Exception:
            pass

    def _mux_async(self, avi_path, aud_path):
        """后台把 .aud 合并进 AVI（不阻塞 UI）；完成后由 tick 弹提示。"""
        def job():
            try:
                from . import avimerge
                out = avi_path + ".mux.avi"
                if avimerge.mux_avi_pcm(avi_path, aud_path, out):
                    os.replace(out, avi_path)
                    try:
                        os.unlink(aud_path)
                    except OSError:
                        pass
                    self._mux_note = ("ok", "声音已合并：%s" % os.path.basename(avi_path))
                else:
                    self._mux_note = ("warn", "声音合并失败，已保留 .aud")
            except Exception:
                self._mux_note = ("warn", "声音合并异常，已保留 .aud")
        try:
            import threading
            threading.Thread(target=job, daemon=True).start()
        except Exception:
            self._mux_note = ("warn", "声音合并线程启动失败")

    def _stop_record(self, silent=False):
        app = self.app
        if app.state.get("recording_live"):
            t0 = time.time()
            path = self._rec_path
            try:
                if app.preview is not None and getattr(app.preview, "proc", None) is not None:
                    os.kill(app.preview.proc.pid, signal.SIGUSR2)
            except OSError:
                pass
            # ★先停麦（~100ms），与录像程序收尾**并行**，不再串行等
            self._audio_stop()
            t_audio = time.time()
            # ★预览程序现在无论有没有帧都会写 done；最多等 1.5s（原来 4s）
            deadline = time.time() + 1.5
            while time.time() < deadline and not os.path.exists("/tmp/preview_rec.done"):
                time.sleep(0.02)
            t_done = time.time()
            app.state["recording"] = False
            app.state["recording_live"] = False
            app.state["rec_path"] = ""
            app.rec_start = None
            self._rec_proc = None
            self._rec_tick_ts = 0.0
            try:
                os.unlink("/tmp/preview_rec.done")
            except OSError:
                pass
            aud = (path[:-4] + ".aud") if path and path.lower().endswith(".avi") else None
            aud_ok = bool(aud and os.path.exists(aud) and os.path.getsize(aud) > 1000)
            saved = ""
            if path and os.path.exists(path) and os.path.getsize(path) > 1024:
                saved = path
            try:
                print("[rec-stop] audio=%.0fms wait_done=%.0fms total=%.0fms size=%.2fMB aud=%s"
                      % ((t_audio - t0) * 1000.0, (t_done - t_audio) * 1000.0,
                         (time.time() - t0) * 1000.0,
                         (os.path.getsize(saved) / 1048576.0) if saved else 0.0,
                         "yes" if aud_ok else "no"))
            except Exception:
                pass
            if not silent:
                if saved:
                    sz = os.path.getsize(saved) / 1048576.0
                    if aud_ok:
                        # ★声音合并在后台线程做（~65ms/几百KB，太长也不堵 UI）
                        app.toast("已保存 %s (%.1fMB)，声音合并中…" % (
                            os.path.basename(saved), sz))
                        self._mux_async(saved, aud)
                    else:
                        app.toast("已保存 %s (%.1fMB)" % (os.path.basename(saved), sz))
                else:
                    app.toast("录像太短，没有保存", warning=True)
            self._hole = None
            app.damage = None
            return
        proc = self._rec_proc
        if proc is None:
            app.state["recording"] = False
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
        except OSError:
            try:
                proc.send_signal(signal.SIGINT)
            except OSError:
                pass
        t0 = time.time()
        while proc.poll() is None and time.time() - t0 < 3.0:
            time.sleep(0.05)
        self._rec_proc = None
        app.state["recording"] = False
        saved = ""
        for cand in (self._rec_path, self._rec_path + "_1.mp4", self._rec_path + ".mp4"):
            if os.path.exists(cand) and os.path.getsize(cand) > 1024:
                saved = cand
                break
        if not saved:
            # 兜底：找最新 rec-*.mp4
            try:
                fs = [os.path.join(self.REC_DIR, f) for f in os.listdir(self.REC_DIR)
                      if f.startswith("rec-") and f.endswith(".mp4")]
                fs.sort(key=lambda p: os.path.getmtime(p))
                if fs and os.path.getsize(fs[-1]) > 1024:
                    saved = fs[-1]
            except OSError:
                pass
        if not silent:
            if saved:
                sz = os.path.getsize(saved) / 1024.0 / 1024.0
                try:
                    base = os.path.basename(saved)
                except Exception:
                    base = saved
                app.toast("已保存 %s (%.1fMB)" % (base, sz))
            else:
                app.toast("录像失败（没有文件）", warning=True)
        self._hole = None
        app.damage = None
        # 恢复预览（如果之前在预览）
        if app.preview is not None:
            app.preview_resume()

    def _cur_mode(self):
        return self.MODES[self.mode_i % len(self.MODES)]

    RES_OPTIONS = ((360, 640, "流畅"), (480, 854, "均衡"), (720, 1280, "高清"))
    VIDEO_SCALES = ((1, "原尺寸"), (2, "1/2"), (3, "1/3"))

    def _current_apply_res(self):
        pv = self.app.preview
        try:
            return int(pv.cfg.get("capture_w", 360)), int(pv.cfg.get("capture_h", 640))
        except Exception:
            return 360, 640

    def _find_res_idx(self, res):
        for i, (w, h, _n) in enumerate(self.RES_OPTIONS):
            if (int(res[0]), int(res[1])) == (w, h):
                return i
        return 0

    def _sel_label(self):
        m = self._cur_mode()
        if m == "录像":
            w, h = self._current_apply_res()
            q = {1: "高清", 2: "标准", 3: "流畅"}.get(self.sel_scale, "标准")
            return "%dx%d·%s" % (w, h, q)
        r = self.sel_res.get(m)
        if r:
            return "%dx%d" % (int(r[0]), int(r[1]))
        w, h = self._current_apply_res()
        return "%dx%d" % (w, h)

    # 录像档位（硬件 MJPEG 不支持缩放，档位改为码率/画质）：低 -> 高
    VIDEO_ORDER = ((3, "流畅"), (2, "标准"), (1, "高清"))

    def _cycle_sel(self, d):
        """上下键只改"待应用"的选择，不重启预览；按 ok 才赋给对应功能。

        d=+1 表示分辨率增大（上键），d=-1 表示减小（下键）。
        """
        m = self._cur_mode()
        if m == "录像":
            scales = [x[0] for x in self.VIDEO_ORDER]
            i = scales.index(self.sel_scale) if self.sel_scale in scales else 0
            i = max(0, min(len(scales) - 1, i + d))   # 到头/到底就停住，不回绕
            self.sel_scale = scales[i]
        else:
            cur = self.sel_res.get(m) or self._current_apply_res()
            i = self._find_res_idx(cur)
            i = max(0, min(len(self.RES_OPTIONS) - 1, i + d))
            w, h, _name = self.RES_OPTIONS[i]
            self.sel_res[m] = (w, h)
        self.app.damage = None

    def _apply_preview_res(self, w, h, toast=False, update_cam_res=True):
        """把（已选中的）预览/拍照分辨率真正应用：重写 conf 并重启预览。

        update_cam_res=True  -> 同时更新"预览分辨率"设置（重启预览功能用）
        update_cam_res=False -> 只影响本次拍照（photo_res 单独保存，不动设置）
        """
        app = self.app
        if update_cam_res:
            app.cfg["cam_res"] = "%dx%d" % (w, h)
        app.cfg["photo_res"] = "%dx%d" % (w, h)
        save_cfg(app)
        pv = app.preview
        if pv is None:
            return False
        pv.cfg["capture_w"], pv.cfg["capture_h"] = w, h
        try:
            from .preview import fit_rect
            pv.set_rect(fit_rect((0, CONTENT_Y0, W - 1, CONTENT_Y1), w, h))
        except Exception:
            pass
        was = bool(app.preview_on or pv.running)
        app.preview_on = False
        if was:
            pv.stop()
        app.preview_on = pv.start()
        app.state["preview"] = app.preview_on
        app.damage = None
        if toast:
            app.toast("预览分辨率：%dx%d" % (w, h))
        if app.preview_on:
            t0 = time.time()
            while time.time() - t0 < 2.5:
                if getattr(pv, "flow", False):
                    break
                time.sleep(0.05)
        return app.preview_on

    def _mem_available_kb(self):
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1])
        except (OSError, IOError, ValueError):
            pass
        return -1

    def _photo_safe_res(self, res):
        """拍照前检查可用内存：720x1280 软件编码内存峰值高，自动降档。"""
        w, h = int(res[0]), int(res[1])
        px = w * h
        need = 15000 if px >= 700000 else (9000 if px >= 400000 else 5000)
        avail = self._mem_available_kb()
        if avail >= 0 and avail < need:
            # 优先退到 480x854（可走硬件拍照，58ms 且省内存），再不行才 360
            low = (480, 854) if avail >= 8000 else (360, 640)
            self.app.toast("可用内存 %dKB 不足，拍照自动降到 %dx%d" % (
                avail, low[0], low[1]), warning=True)
            return low
        return (w, h)

    def _exec_photo(self):
        app = self.app
        sel = self._photo_safe_res(self.sel_res.get("拍照") or self._current_apply_res())
        cur = self._current_apply_res()
        app.cfg["photo_res"] = "%dx%d" % (int(sel[0]), int(sel[1]))
        save_cfg(app)
        if (int(sel[0]), int(sel[1])) != (cur[0], cur[1]):
            app.toast("切换到拍照分辨率 %dx%d…" % (int(sel[0]), int(sel[1])))
            self._apply_preview_res(int(sel[0]), int(sel[1]), update_cam_res=False)
        self._take_photo()

    def _cycle_mode(self, d):
        self.mode_i = (self.mode_i + d) % len(self.MODES)
        self.app.damage = None

    def _exec_mode(self):
        app = self.app
        m = self._cur_mode()
        if m == "重启预览":
            sel = self.sel_res.get("重启预览") or self._current_apply_res()
            app.cfg["cam_res"] = "%dx%d" % (int(sel[0]), int(sel[1]))
            save_cfg(app)
            if tuple(self._current_apply_res()) != (int(sel[0]), int(sel[1])):
                self._apply_preview_res(int(sel[0]), int(sel[1]), toast=True)
            else:
                app.preview_suspend()
                app.preview_resume()
                app.toast("预览已重启（%dx%d）" % (int(sel[0]), int(sel[1])) if app.preview_on
                          else "预览起不来")
            app.damage = None
        elif m == "拍照":
            self._exec_photo()
        elif m == "录像":
            if app.state.get("recording"):
                self._stop_record()
            elif app.preview_visible():
                app.cfg["video_scale"] = str(self.sel_scale)
                save_cfg(app)
                self._start_record()
            else:
                app.toast("预览没起来，无法录像", warning=True)

    def _snapshot_photo(self):
        """让预览进程(SIGUSR1)把当前帧存成 JPEG，不重启预览 -> 无黑屏。

        返回 True 表示拍照成功；False 走原流程。
        """
        app = self.app
        pv = app.preview
        if pv is None or not getattr(pv, "snapshot_capable", False):
            return False
        proc = getattr(pv, "proc", None)
        if proc is None or proc.poll() is not None:
            return False

        try:
            for f in ("/tmp/preview_snap.ok", "/tmp/preview_snap.jpg"):
                try:
                    os.unlink(f)
                except OSError:
                    pass
            os.kill(proc.pid, signal.SIGUSR1)
            deadline = time.time() + 2.0
            while time.time() < deadline:
                if os.path.exists("/tmp/preview_snap.ok") and os.path.getsize("/tmp/preview_snap.jpg") > 1024:
                    break
                time.sleep(0.02)
            else:
                return False
            # 原子挪到相册目录，按递增编号命名
            try:
                os.makedirs("/mnt/UDISK/DCIM", exist_ok=True)
            except OSError:
                pass
            n = 1
            while os.path.exists("/mnt/UDISK/DCIM/photo-%04d.jpg" % n):
                n += 1
            dst = "/mnt/UDISK/DCIM/photo-%04d.jpg" % n
            # /tmp 是 tmpfs，跨设备 rename 会 EXDEV；先读再写
            with open("/tmp/preview_snap.jpg", "rb") as src:
                data = src.read()
            with open(dst, "wb") as out:
                out.write(data)
            try:
                os.unlink("/tmp/preview_snap.jpg")
            except OSError:
                pass
            try:
                os.unlink("/tmp/preview_snap.ok")
            except OSError:
                pass
            app.state["photo_msg"] = "已保存 " + os.path.basename(dst)
            try:
                app.toast(app.state["photo_msg"])
            except Exception:
                pass
            app.damage = None
            return True
        except (OSError, IOError):
            return False

    def _take_photo(self):
        """长按 ok 拍照：停预览 -> 640x480 硬件 JPEG -> 立刻恢复预览。

        2026-11-28 稳定性修复：
          * 960x540 在"预览刚停"的内存状态下仍可能 OOM（会把 dropbear/GUI 拖死），
            改成 640x480，并在拍前检查/掉缓存；
          * 脚本用独立进程组启动，超时直接杀整组，避免卡死的 sample 一直占着 VIN；
          * 拍完只等 0.25s 就重启预览（尽量缩短黑屏），不再画任何额外界面。
        """
        app = self.app
        if app.state.get("photo_busy"):
            return
        app.state["photo_busy"] = True
        was_on = bool(app.preview_on)
        t0 = time.time()
        msg = "拍照失败"
        try:
            # ★优先：预览进程内快照（不黑屏）。失败再走老的"停预览->sample"流程。
            if was_on and self._snapshot_photo():
                app.state["photo_busy"] = False
                app.damage = None
                return
        except Exception:
            pass
        try:
            if was_on:
                app.preview_suspend()
            # 只在内存紧张时才掉缓存：平时掉缓存会把 sample 二进制踢出 page cache，
            # 反而让拍照冷启动更慢（实测 3.6s -> 2.4s 的差别）。
            def _avail():
                try:
                    return int([l for l in open("/proc/meminfo")
                                if l.startswith("MemAvailable:")][0].split()[1])
                except Exception:
                    return 0
            avail = _avail()
            if avail and avail < 15000:
                try:
                    with open("/proc/sys/vm/drop_caches", "w") as f:
                        f.write("3\n")
                except (OSError, IOError):
                    pass
                avail = _avail()
            if avail and avail < 12000:
                msg = "内存不足（%dKB），稍后再拍" % avail
            else:
                exe = "/mnt/UDISK/takephoto.sh"
                if not os.path.exists(exe):
                    exe = "/usr/share/v851s_ui/takephoto.sh"
                proc = subprocess.Popen(["/bin/sh", exe],
                                        stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL,
                                        start_new_session=True)
                try:
                    out, _ = proc.communicate(timeout=25)
                except subprocess.TimeoutExpired:
                    # 先 SIGINT 让 sample 自己收尾（SIGKILL 卡住的 sample 会把 VIN 楔死，只能断电）
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGINT)
                    except OSError:
                        try:
                            proc.terminate()
                        except OSError:
                            pass
                    try:
                        out, _ = proc.communicate(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        except OSError:
                            proc.kill()
                        proc.communicate()
                        out = b""
                lines = (out or b"").decode("utf-8", "replace").strip().splitlines()
                line = lines[-1] if lines else ""
                if line.startswith("PHOTO_OK"):
                    msg = "已保存 " + line.split(" ", 1)[1]
                elif line.startswith("PHOTO_NOMEM"):
                    msg = "内存不足，稍后再拍"
        except Exception as e:
            msg = "拍照失败(%s)" % e
        finally:
            # 拍照脚本若被中断/失败，可能留下 sample 占着 VIN：先温和清理，再起预览
            try:
                from . import mpputil as _mu
                _mu.cleanup_stray_samples(grace_s=1.5)
            except Exception:
                pass
            # 给 VIN 一点点收尾时间再重新起预览（比 0 延迟稳，黑屏也短）
            time.sleep(0.15)
            if was_on:
                app.preview_resume()
            app.state["photo_busy"] = False
            app.damage = None
        app.state["photo_msg"] = msg
        try:
            app.toast(msg)
        except Exception:
            pass
        self.t_msg = msg

    def key(self, ev):
        app = self.app
        # 2026-11-29：长按会抑制 click（keys.py 状态机），这里统一同时认 long，
        # 否则"按久一点"会看起来没反应。
        if app.state.get("recording"):
            if ev.action in ("click", "long") and ev.key in ("ok", "back"):
                self._stop_record()
                return True
            return False
        if app.state.get("photo_busy"):
            return False
        if ev.action in ("click", "long") and ev.key in ("left", "right"):
            self._cycle_mode(-1 if ev.key == "left" else 1)
            return True
        if ev.action in ("click", "long") and ev.key in ("up", "down"):
            self._cycle_sel(1 if ev.key == "up" else -1)
            return True
        if ev.action in ("click", "long") and ev.key == "ok":
            self._exec_mode()
            return True
            # 2026-11-18: 拍照在 64MB 板上会被 OOM 杀掉（实测停 GUI 腾到 33MB 仍 OOM），
            # 暂时不绑定到 ok；保留 _take_photo 供以后内存更大时使用。
            app.preview_suspend()
            app.preview_resume()          # 手动重试 = 重试计数归零，重新开一轮
            if app.preview_on:
                app.toast("预览已起")
            else:
                # 预览后端可能压根没接（离屏/--preview none），别在这里崩
                reason = (app.preview.msg if app.preview is not None else "") or "没有预览后端"
                app.toast("仍起不来：%s" % reason, warning=True)
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "back":
            app.pop()
            return True
        return False

    def tick(self, now):
        app = self.app
        note = getattr(self, "_mux_note", None)
        if note is not None:
            self._mux_note = None
            try:
                app.toast(note[1], warning=(note[0] == "warn"))
            except Exception:
                pass
        # Toast 画在预览透明洞上后，洞本身不会自动重挖 -> 旧像素会残留。
        # toast 消失的那一帧强制重置 hole，下一帧重新 punch（否则"已保存"会一直糊在画面上）。
        had = getattr(self, "_had_toast", False)
        has = bool(app.toasts)
        if had and not has:
            self._hole = None
            app.damage = None
        self._had_toast = has
        rec_now = bool(app.state.get("recording"))
        if rec_now != getattr(self, "_was_recording", False):
            self._was_recording = rec_now
            self._hole = None
            app.damage = None
        if app.state.get("recording"):
            if app.state.get("recording_live") and (
                    app.preview is None or not app.preview.running):
                self._audio_stop()
                app.state["recording"] = False
                app.state["recording_live"] = False
                app.state["rec_path"] = ""
                app.rec_start = None
                self._rec_proc = None
                self._hole = None
                app.damage = None
                try:
                    app.toast("预览中断，录像已停止", warning=True)
                except Exception:
                    pass
                return
            p = self._rec_proc
            if p is not None and p.poll() is not None:
                # 录像进程自己退了：走正规收尾（保存文件/恢复预览/提示）
                try:
                    self._stop_record()
                except Exception:
                    app.state["recording"] = False
                    app.damage = None
            elif now - self._rec_tick_ts > 0.8:
                self._rec_tick_ts = now
                # ★计时只重绘 状态栏 + 预览顶部 HUD，不再每 0.8s 整页重画
                dmg = [(0, 0, W - 1, STATUS_H - 1)]
                try:
                    r = app.preview_rect()
                except Exception:
                    r = None
                if r:
                    dmg.append((r[0], r[1], r[0] + r[2] - 1, r[1] + 34))
                app.damage = dmg
                app.bars_dirty = True
        if app.state.get("recording"):
            return                        # 录像中不跑 VIN 采样/整页刷新
        if now - self._t < 1.0:
            return
        self._t = now
        # 2026-11-20: 原来 _vin_fps() 会 time.sleep(0.6) 阻塞 UI；改成跨 tick 增量采样
        try:
            from . import mpputil
            nodes = mpputil.vin_nodes()
        except Exception:
            nodes = {}
        now_t = time.time()
        prev = getattr(self, "_vs", None)
        self._vs = (now_t, sum(nodes.values()) if nodes else 0)
        if nodes and prev and now_t - prev[0] > 0.2:
            dt = now_t - prev[0]
            f = round((sum(nodes.values()) - prev[1]) / dt, 1)
            if f >= 0:
                self._fps = f
                self.app.damage = None

    def redraw(self, scr, rect):
        if self.app.state.get("recording"):
            self.draw(scr)               # 录像分支的 draw 本身只画 HUD/面板
            return
        Page.redraw(self, scr, rect)

    def hole_rect(self):
        app = self.app
        pv = app.preview
        if pv is None or pv.cfg.get("mode") != "mpp": return None
        if not getattr(pv, "running", False): return None
        # 老录像方案会停预览，不能挖洞；边录边预览时预览仍在跑，必须保持洞
        if app.state.get("recording") and not app.state.get("recording_live"):
            return None
        r = app.preview_rect()
        return (r[0], r[1], r[2], r[3]) if r else None

    def draw(self, scr):
        app = self.app
        if app.state.get("recording"):
            el = int(time.time() - self._rec_t0)
            if app.state.get("recording_live"):
                r = None
                try:
                    r = app.preview_rect()
                except Exception:
                    r = None
                if r:
                    hole = (r[0], r[1], r[2], r[3])
                    if getattr(self, "_hole", None) != hole:
                        scr.punch((r[0], r[1], r[0] + r[2] - 1, r[1] + r[3] - 1))
                        self._hole = hole
                    scr.rect(r[0], r[1], r[0] + r[2] - 1, r[1] + 34, C.PANEL)
                    scr.rect(r[0] + 8, r[1] + 10, r[0] + 22, r[1] + 24, C.ACCENT)
                    # 计时统一放在顶部状态栏（红色 时:分:秒 + 剩余），这里不再重复显示秒数
                    D.text(scr, r[0] + 30, r[1] + 8, 16,
                           "录像中 · %s · ok停止" % self._sel_label(),
                           C.TEXT, C.PANEL)
                    return
            self._hole = None
            scr.rect(0, CONTENT_Y0, W - 1, CONTENT_Y1, C.PANEL)
            cy = CONTENT_Y0 + (CONTENT_Y1 - CONTENT_Y0) // 2
            scr.rect(W // 2 - 60, cy - 70, W // 2 - 44, cy - 54, C.ACCENT)
            D.text_center(scr, W // 2 + 10, cy - 76, 24, "REC %02d:%02d" % (el // 60, el % 60), C.TEXT)
            D.text_center(scr, W // 2, cy + 10, 16, "MJPEG 录像中", C.TEXT_DIM)
            try:
                base = os.path.basename(self._rec_path)
            except Exception:
                base = "rec.mp4"
            D.text_center(scr, W // 2, cy + 40, 16, base, C.TEXT_DIM)
            D.text_center(scr, W // 2, cy + 80, 16, "按 ok 停止", C.TEXT_OFF)
            return
        running = app.preview_visible()
        if running:
            r = app.preview_rect()
            # 2026-11-17: 只有 mpp(VO 层) 才需要在 UI 层挖洞；
            # v4l2 后端是直接写 fb0，挖洞反而让该区域变黑并造成闪烁。
            if app.preview.cfg["mode"] == "mpp":
                hole = (r[0], r[1], r[2], r[3])
                if getattr(self, "_hole", None) != hole:
                    scr.punch((r[0], r[1], r[0] + r[2] - 1, r[1] + r[3] - 1)); self._hole = hole
                else:
                    scr.punch((r[0] + 2, r[1] + 2, r[0] + 2 + 240, r[1] + 2 + 44))
            if self._fps is not None:      # 读不到出帧速率就不画角标（不再只显示 "fps" 文本）
                txt = "%5.1f fps" % self._fps
                scr.rect(r[0] + 4, r[1] + 4, r[0] + 4 + 8 * len(txt) + 12, r[1] + 34, C.PANEL)
                D.text(scr, r[0] + 10, r[1] + 11, 16, txt, C.TEXT, C.PANEL)
            # 功能轮盘：左右切换，ok 执行；画在预览底部（HUD）
            bh = 34
            by = r[1] + r[3] - bh
            scr.rect(r[0], by, r[0] + r[2] - 1, r[1] + r[3], C.PANEL)
            mlabel = self._cur_mode()
            txt = "<  %s · %s >" % (mlabel, self._sel_label())
            D.text_center(scr, r[0] + r[2] // 2, by + 9, 16, txt, C.TEXT)
            D.text_center(scr, r[0] + r[2] // 2, r[1] + 40, 12,
                          "左右切换 · 上下选分辨率 · ok 应用", C.TEXT_OFF, C.PANEL)
        else:
            # 预览没在跑：把**真实状态**讲清楚（自动重试用完 vs 没起来），并给出下一步动作。
            gave_up = getattr(app, "preview_gave_up", False)
            tries = getattr(app, "preview_tries", 0)
            scr.rect(0, CONTENT_Y0, W - 1, CONTENT_Y1, C.PANEL)
            # 功能轮盘（预览没起也能切换并 ok 执行）
            scr.rect(0, CONTENT_Y0, W - 1, CONTENT_Y0 + 32, C.PANEL_HI)
            D.text_center(scr, W // 2, CONTENT_Y0 + 8, 16,
                          "<  %s  >" % self._cur_mode(), C.TEXT)
            y = CONTENT_Y0 + 70
            D.text_center(scr, W // 2, y, 24,
                          "预览已放弃" if gave_up else "预览未运行",
                          C.WARN if gave_up else C.TEXT_OFF, C.PANEL)
            y += 44
            msg = (app.preview.msg if app.preview else "") or "没有预览后端"
            D.text_center(scr, W // 2, y, 16, msg[:26], C.TEXT_DIM, C.PANEL)
            y += 34
            if tries:
                D.text_center(scr, W // 2, y, 16, "已自动重试 %d 次" % tries,
                              C.TEXT_DIM, C.PANEL)
                y += 34
            D.text_center(scr, W // 2, y + 6, 16, "按 ok 重新起流", C.TEXT, C.PANEL)
            D.text_center(scr, W // 2, y + 38, 16,
                          "若一直起不来：断电重启", C.TEXT_OFF, C.PANEL)
        y = CONTENT_Y1 - 46
        D.text(scr, 16, y, 16, "VIN", C.TEXT_DIM)
        D.text(scr, 64, y, 16,
               " ".join("%s=%s" % (k, v) for k, v in sorted(self._nodes.items())) or "—",
               C.TEXT_OFF)
        D.text(scr, 16, y + 22, 16, "状态", C.TEXT_DIM)
        msg = "预览中" if running else ((app.preview.msg if app.preview else "") or "未接线")
        # 按**显示宽度**裁到画得下的宽度（汉字 2 列 / ASCII 1 列）：不然右侧会被屏幕切掉
        out, w = "", 0
        for ch in msg:
            cw = 1 if ord(ch) < 0x2000 else 2
            if w + cw > 48:
                out += "…"
                break
            out += ch
            w += cw
        D.text(scr, 64, y + 22, 16, out, C.TEXT if running else C.WARN)


def maint_run(app, what):
    """维护动作（诊断页/系统页共用）：全是板上真命令，不是假动作。"""
    if what == "重起预览":
        # ★预览后端可能是 None（--preview none / --safe / 没有相机时的降级）
        if app.preview is None:
            app.toast("没有预览后端（--preview none / --safe）", warning=True)
            return
        app.preview_suspend()
        app.preview_resume()
        if app.preview_on:
            app.toast("已重起预览（若失败会自动重试 %s 次）"
                      % app.preview.cfg.get("retry"))
        else:
            app.toast("仍起不来：%s" % (app.preview.msg or "未知原因"), warning=True)
    elif what == "重启界面":
        app.toast("重启界面…（由启动器拉起）")
        app.exit_reason = "restart"
        app.running = False
    elif what == "进入命令行":
        app.enter_console()
    elif what == "清空日志":
        try:
            with open(LOG_PATH, "w"):
                pass
            app.toast("已清空 %s" % LOG_PATH)
        except Exception as e:
            app.toast("清空失败：%s" % e, warning=True)


class SystemPage(Page):
    """系统页：实时信息 + 开机行为开关 + 维护动作（原"启动"页已并入这里）。

    2026-11-27 重构（用户同意）：主页去掉"启动"，把三态开关和试录搬进系统页，
    维护动作与诊断页共用 maint_run，一个页面管"看状态 / 定开机行为 / 做维护"。

    信息只显示真值（读不到就跳过，不编造）；开关写 /mnt/UDISK/boot.flags。
    """
    title = "系统"
    animated = True
    TOGGLES = (("摄像头", "camera"), ("WiFi", "wifi"), ("喇叭", "spk"))
    ACTIONS = ("试录 3 秒", "重起预览", "重启界面", "清空日志", "进命令行", "诊断详情")

    def __init__(self, app):
        Page.__init__(self, app)
        self._t = 0.0
        self.focus = 0
        self.boot = BootPage(app)      # 复用启动页的三态开关/试录实现
        self.flags = self.boot.flags
        self._rows = self._read()
        self.rows = self._read_all()

    # ---------- 数据 ----------
    def _read(self):
        rows = [("版本", "v" + _version())]
        try:
            up = float(open("/proc/uptime").read().split()[0])
            rows.append(("运行", "%dd %02d:%02d:%02d" % (up // 86400, (up % 86400) // 3600,
                                                       (up % 3600) // 60, up % 60)))
        except Exception:
            pass
        try:
            mi = {}
            for line in open("/proc/meminfo"):
                k, _, v = line.partition(":")
                mi[k] = int(v.split()[0])
            rows.append(("内存", "%.0f/%.0f MB 已用/总" % (
                (mi["MemTotal"] - mi["MemAvailable"]) / 1024.0, mi["MemTotal"] / 1024.0)))
        except Exception:
            pass
        # ★2026-11-27：/mnt/extsd 平时挂的是 **boot-res 分区（mmcblk0p1，512KB）**，
        # 不是 SD 卡；以前这里会显示"SD卡 0.0/0.0 GB"，是误导。只在真有卡时显示。
        for name, mnt in (("UDISK", "/mnt/UDISK"), ("SD卡", "/mnt/extsd")):
            try:
                src = ""
                with open("/proc/mounts") as _mf:
                    for _line in _mf:
                        _p = _line.split()
                        if len(_p) >= 2 and _p[1] == mnt:
                            src = _p[0]
                            break
                if name == "SD卡" and (not src or "mmcblk0p1" in src):
                    continue
                st = os.statvfs(mnt)
                total = st.f_blocks * st.f_frsize
                if total < 16 * 1024 * 1024:      # 太小的是分区，不是存储卡
                    continue
                rows.append((name, "%.1f/%.1f GB 可用/总" % (
                    st.f_bavail * st.f_frsize / 1073741824.0,
                    total / 1073741824.0)))
            except Exception:
                pass
        fps, nodes = _vin_fps()
        rows.append(("出帧", ("%.1f fps" % fps) if nodes else "读不到（没有相机流）"))
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                rows.append(("温度", "%.1f C" % (int(f.read().strip()) / 1000.0)))
        except Exception:
            pass
        return rows

    def _toggle_real(self, key):
        app = self.app
        if key == "camera":
            pv = app.preview
            return "预览在跑" if (pv is not None and pv.running) else "预览未运行"
        if key == "wifi":
            try:
                return open("/sys/class/net/wlan0/operstate").read().strip()
            except (OSError, IOError):
                return "没有 wlan0"
        return "音量 " + self.boot._vol()

    def _read_all(self):
        rows = []
        for name, key in self.TOGGLES:
            rows.append((name, bootflags.LABEL.get(self.flags.get(key), "?"),
                         self._toggle_real(key)))
        return rows

    def _sel_count(self):
        return len(self.TOGGLES) + len(self.ACTIONS)

    def _is_toggle(self):
        return self.focus < len(self.TOGGLES)

    # ---------- 交互 ----------
    def hints(self):
        toggle = self._is_toggle()
        return {"back": ("返回", True),
                "up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < self._sel_count() - 1),
                "left": ("切状态", toggle), "right": ("切状态", toggle),
                "ok": ("执行", True)}

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            app.pop()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(self._sel_count() - 1, self.focus + d))
            app.damage = None
            return True
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            if not self._is_toggle():
                return True
            name, key = self.TOGGLES[self.focus]
            self.flags[key] = bootflags.cycle(self.flags.get(key, "auto"),
                                              -1 if ev.key == "left" else 1)
            good, err = bootflags.write(self.flags)
            app.toast("%s：%s" % (name, bootflags.LABEL[self.flags[key]]), warning=not good)
            self.rows = self._read_all()
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "ok":
            if self._is_toggle():
                name, _key = self.TOGGLES[self.focus]
                self.boot._apply(name)
                self.rows = self._read_all()
            else:
                _what = self.ACTIONS[self.focus - len(self.TOGGLES)]
                if _what == "试录 3 秒":
                    self.boot._start_clip()
                elif _what == "诊断详情":
                    app.push(DiagPage(app))      # 实时 VIN 帧率/日志等详细诊断
                    app.damage = None
                    return True
                else:
                    maint_run(app, _what)
            app.damage = None
            return True
        return False

    def tick(self, now):
        if now - self._t < 0.5:
            return
        self._t = now
        self.boot._poll_clip()
        rows = self._read_all()
        if rows != self.rows:
            self.rows = rows
            self.app.damage = None
        # 信息区每 2s 刷一次（statvfs 不便宜，别每 tick 都跑）
        if now - getattr(self, "_info_t", 0.0) > 2.0:
            self._info_t = now
            rows = self._read()
            if rows != self._rows:
                self._rows = rows
                self.app.damage = None

    # ---------- 绘制 ----------
    def draw(self, scr):
        y = CONTENT_Y0 + 8
        for k, v in self._rows:
            D.text(scr, 20, y, 16, k, C.TEXT_DIM)
            D.text(scr, 104, y, 16, str(v)[:26], C.TEXT)
            y += 28
        y += 6
        scr.hline(16, W - 17, y, C.LINE)
        y += 10
        D.text(scr, 20, y, 16, "启动行为（左右切状态，ok 执行）", C.TEXT_DIM)
        y += 26
        for i, (name, state, real) in enumerate(self.rows):
            focused = (self.focus == i)
            bg = C.FOCUS if focused else C.PANEL
            scr.rect(12, y - 4, W - 13, y + 25, bg)
            if focused:
                scr.rect(12, y - 4, 15, y + 25, C.FOCUS_EDGE)
            D.text(scr, 20, y, 16, name, C.TEXT if focused else C.TEXT_DIM, bg)
            D.text(scr, 136, y, 16, state, C.TEXT if focused else C.TEXT_DIM, bg)
            D.text(scr, 236, y, 16, str(real)[:14], C.TEXT_OFF, bg)
            y += 34
        y += 6
        scr.hline(16, W - 17, y, C.LINE)
        y += 10
        D.text(scr, 20, y, 16, "维护（ok 执行）", C.TEXT_DIM)
        y += 26
        for j, label in enumerate(self.ACTIONS):
            focused = (self.focus == len(self.TOGGLES) + j)
            bg = C.FOCUS if focused else C.PANEL
            scr.rect(12, y - 4, W - 13, y + 25, bg)
            if focused:
                scr.rect(12, y - 4, 15, y + 25, C.FOCUS_EDGE)
            D.text(scr, 40, y, 16, label, C.TEXT if focused else C.TEXT_DIM, bg)
            y += 34


class BootPage(Page):
    """启动页：**真的启动开关**（三态）+ 真的录音试录。

    三态（auto=开机自启 / on=现在打开 / off=关闭）写进 /mnt/UDISK/boot.flags
    （见 ui/bootflags.py）：
      * camera -> /usr/bin/gui 开机读它决定要不要自动起预览
      * wifi   -> S99gui 开机读它决定 wlan0 up/down
      * spk    -> S99gui 开机读它决定是否套用 spk_vol
    页面上的 ok = "按当前状态立刻执行"，状态显示全是从板子上读回来的真值。
    """
    title = "启动"
    animated = True
    ITEMS = ("摄像头", "WiFi", "喇叭", "录音(咪头)")

    def __init__(self, app):
        Page.__init__(self, app)
        self.focus = 0
        self.flags = bootflags.read()
        self._t = 0.0
        self.clip = None                 # arecord 子进程
        self.clip_path = None
        self.clip_msg = "按 ok 试录 3 秒（存 /mnt/UDISK/MIC_xxxx.wav）"
        self._clip_t = 0.0
        self._vol_cache, self._vol_t = "", 0.0     # amixer 读数缓存（tick 0.5s 一次）
        self._mic_cache, self._mic_t = "", 0.0    # arecord -l 缓存
        self.rows = self._read()

    # ---------- 真实状态 ----------
    def _read(self):
        """每行 = (标题, 三态文字, 真实状态文字)。测不到就写"读不到"，不编造。"""
        import subprocess
        app = self.app
        pv = app.preview
        rows = []
        rows.append(("摄像头", bootflags.LABEL.get(self.flags.get("camera"), "?"),
                     "预览在跑" if (pv is not None and pv.running) else "预览未运行"))
        try:
            st = open("/sys/class/net/wlan0/operstate").read().strip()
        except (OSError, IOError):
            st = "没有 wlan0"
        rows.append(("WiFi", bootflags.LABEL.get(self.flags.get("wifi"), "?"), st))
        rows.append(("喇叭", bootflags.LABEL.get(self.flags.get("spk"), "?"),
                     "音量 " + self._vol()))
        mic = self._mic_name()
        if self.clip is not None and self.clip.poll() is None:
            rows.append(("录音(咪头)", "录制中", "%.1fs" % (time.time() - self._clip_t)))
        else:
            rows.append(("录音(咪头)", "试录", self.clip_msg))
        return rows

    def _vol(self, ttl=3.0):
        """真读 ALSA 音量。**带缓存**：tick 每 0.5s 跑一次，别每次都 fork 一个进程。"""
        import re
        import subprocess
        if self._vol_cache and (time.time() - self._vol_t) < ttl:
            return self._vol_cache
        try:
            out = subprocess.Popen(["amixer", "get", "DAC volume"], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE).communicate()[0].decode("utf-8", "ignore")
        except OSError:
            return "读不到（没有 amixer）"
        m = re.search(r"\[(\d+)%\]", out)
        self._vol_cache = (m.group(1) + "%") if m else "读不到"
        self._vol_t = time.time()
        return self._vol_cache

    def _mic_name(self, ttl=30.0):
        if self._mic_cache and (time.time() - self._mic_t) < ttl:
            return self._mic_cache
        self._mic_cache = self._mic_probe()
        self._mic_t = time.time()
        return self._mic_cache

    @staticmethod
    def _mic_probe():
        """真录音设备名（arecord -l 的第一张卡）。"""
        import subprocess
        try:
            out = subprocess.Popen(["arecord", "-l"], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE).communicate()[0].decode("utf-8", "ignore")
        except OSError:
            return "没有 arecord"
        for line in out.splitlines():
            if line.strip().startswith("card "):
                return line.split(":")[-1].strip()[:14]
        return "未检测到录音设备"

    # ---------- 真实动作 ----------
    def _apply(self, name):
        """按当前状态立刻执行（不是假动作：都是板上真命令）。"""
        import subprocess
        app = self.app
        key = {"摄像头": "camera", "WiFi": "wifi", "喇叭": "spk"}[name]
        state = self.flags.get(key, "auto")
        if key == "camera":
            if state == "off":
                app.preview_suspend()
                app.toast("预览已停")
            else:
                app.preview_resume()
                app.toast("预览已起" if app.preview_on else "预览起不来，看日志")
            return
        if key == "wifi":
            if state == "off":
                cmd = ["ifconfig", "wlan0", "down"]
            else:
                cmd = ["ifconfig", "wlan0", "up"]
        else:                                  # 喇叭：auto/on 用 spk_vol，off 静音
            vol = self.flags.get("spk_vol", "75") if state != "off" else "0"
            cmd = ["amixer", "-q", "sset", "DAC volume", vol + "%"]
        try:
            rc = subprocess.call(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self._vol_t = 0.0                     # 设完立刻重读一次，别显示旧值
        except OSError as e:
            app.toast("执行失败：%s" % e, warning=True)
            return
        app.toast(("%s -> %s" % (name, self._vol())) if key == "spk"
                  else ("%s %s" % (name, "已执行" if rc == 0 else "失败 rc=%d" % rc)),
                  warning=(rc != 0))

    def _start_clip(self, secs=3):
        """真试录：arecord 3 秒存 wav。不覆盖旧文件，编号往后排。"""
        import subprocess
        if self.clip is not None and self.clip.poll() is None:
            return
        # ★录之前必须把麦打开（2026-10-23 实测）：板上 codec 的 `MIC1` 开机默认是 **off**，
        #   只跑 arecord 的话 ADC 只拿到一条**直流** —— 文件 2.0s / 16kHz / 格式全对，
        #   但 AC-RMS 只有 -75dBFS（纯量化抖动），播放出来"全静音"，极容易误判成咪头坏。
        #   实测打开 MIC1 后同一位置立刻变成 -43dBFS（差 30 多 dB）。代价 ~10ms，值得。
        #   注意：simple control 名是 `MIC1`，写 'MIC1 Switch' 会报 "Unable to find"。
        try:
            subprocess.call(["amixer", "-q", "sset", "MIC1", "on"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            pass
        # ★咪头工作点（2026-10-24 定，2026-10-27 复核修正）：
        #   ① Input Select = **differ**。板上的接法是 P 脚接咪头、N 脚经 C365 交流接地，
        #      走差分能把两脚**共模**的 1.8V 偏置和工频一起抵掉。
        #      实测 single 模式：噪声高 5.5dB，而且会**自激**（646/660/1314 Hz 成对强峰、
        #      底噪 -35.2dBFS、峰值 -11.2）✗ —— 别用 single。
        #   ② gain = **26**。0~31，**每档 1dB**；底噪严格 1:1 跟着增益走
        #      （关掉功放重测：10→31 档 -61.9 → -41.2 dBFS）→ 调增益**不改善信噪比**，只影响余量。
        #      ★注意：26 档时 30cm 正常说话的峰值已经到 **0dBFS（真削顶）**，50cm 峰值 -0.3dBFS。
        #      要"远近都能录"就用 **20 档**（多 6dB 余量，SNR 一分不变）。
        #   ③ ADCHPF = **On**（★枚举值是大写！写小写 on 会报 "amixer: Invalid command!"）：
        #      codec 的硬件高通，实测 DC −1.13% → 0.00%、50Hz −31.8 → −47.2 dBFS ✓。
        #   ④ ADC volume = 185：>=200 时直流偏置会被放大到 ~80% FS 开始削顶
        #      （235 时 59% 样本削顶），185 是实测的甜点。
        #   2026-10-27 实测的真实信噪比（房间噪声 -30dBFS，主机风扇 1m）：
        #      30cm 数数 → 语音 -12.6dBFS ⇒ SNR **+17.4dB**；50cm → -16.8 ⇒ **+13.2dB**；
        #      再过一道谱减（tools/nr2.py）能到 +24.2 / +20.2 dB。
        #      深夜无人时房间噪声 -48.8dBFS，同样的音源能再高 19dB。
        for ctl, val in (("MIC1 Input Select", "differ"),
                         ("MIC1 gain volume", "26"),
                         ("ADCHPF", "On"),
                         ("ADC1 volume", "185"), ("ADC2 volume", "185")):
            try:
                subprocess.call(["amixer", "-q", "sset", ctl, val],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError:
                pass
        # ★录音前把喇叭静音（2026-10-27 实测）：功放/DAC 开着时录音底噪是 **-30dBFS**，
        #   同样条件关掉是 -46~-49dBFS ⇒ 白丢 **16dB** 信噪比；顺手也防了"录的时候自己响"的啸叫。
        #   录完在 _poll_clip() 里恢复原状态（只恢复本来就开着的）。
        self._spk_bak = None
        try:
            out = subprocess.Popen(["amixer", "-q", "sget", "SPK"],
                                   stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE).communicate()[0]
            if b"[on]" in out:
                self._spk_bak = "on"
                subprocess.call(["amixer", "-q", "sset", "SPK", "off"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            pass
        n = 1
        while n < 9999 and os.path.exists("/mnt/UDISK/MIC_%04d.wav" % n):
            n += 1
        self.clip_path = "/mnt/UDISK/MIC_%04d.wav" % n
        cmd = ["arecord", "-d", str(secs), "-f", "S16_LE", "-r", "16000", "-c", "1",
               self.clip_path]
        self.clip_msg = "开始录音…"
        try:
            self.clip = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            self.clip = None
            self.clip_msg = "起不来：%s" % e
            return
        self._clip_t = time.time()

    def _poll_clip(self):
        if self.clip is None or self.clip.poll() is None:
            return
        rc = self.clip.returncode
        err = self.clip.stderr.read().decode("utf-8", "ignore").strip().splitlines()
        self.clip = None
        # 恢复录音期间被静音的喇叭（见 _start_clip 的 ★录音前静音）
        if getattr(self, "_spk_bak", None) == "on":
            self._spk_bak = None
            import subprocess
            try:
                subprocess.call(["amixer", "-q", "sset", "SPK", "on"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError:
                pass
        name = os.path.basename(self.clip_path or "")
        sz = 0
        try:
            sz = os.path.getsize(self.clip_path)
        except OSError:
            pass
        if rc == 0 and sz > 44:
            self.clip_msg = "已保存 %s (%d KB)" % (name, sz // 1024)
        else:
            self.clip_msg = "失败 rc=%d %s" % (rc, (err[-1][:26] if err else ""))

    # ---------- 按键 ----------
    def hints(self):
        return {"back": ("返回", True),
                "up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.ITEMS) - 1),
                "left": ("切状态", self.focus < 3), "right": ("切状态", self.focus < 3),
                "ok": ("录音" if self.focus == 3 else "执行", True)}

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            app.pop()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(len(self.ITEMS) - 1, self.focus + d))
            self.rows = self._read()
            app.damage = None
            return True
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            if self.focus >= 3:
                return True
            key = ("camera", "wifi", "spk")[self.focus]
            self.flags[key] = bootflags.cycle(self.flags.get(key, "auto"),
                                              -1 if ev.key == "left" else 1)
            ok, err = bootflags.write(self.flags)
            app.toast("%s：%s" % (self.ITEMS[self.focus], bootflags.LABEL[self.flags[key]]),
                      warning=not ok)
            if not ok:
                app.toast("写 boot.flags 失败：%s" % err, warning=True)
            self.rows = self._read()
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "ok":
            if self.focus == 3:
                self._start_clip()
                self.rows = self._read()
                app.damage = None
            else:
                self._apply(self.ITEMS[self.focus])
                self.rows = self._read()
                app.damage = None
            return True
        return False

    def tick(self, now):
        if now - self._t < 0.5:
            return
        self._t = now
        self._poll_clip()
        rows = self._read()
        if rows != self.rows:
            self.rows = rows
            self.app.damage = None

    def draw(self, scr):
        y = CONTENT_Y0 + 14
        for i, (name, state, real) in enumerate(self.rows):
            focused = (i == self.focus)
            bg = C.FOCUS if focused else C.BG
            scr.rect(10, y - 4, W - 11, y + 30, bg)
            D.text(scr, 18, y, 16, name, C.TEXT if focused else C.TEXT_DIM, bg)
            D.text(scr, 150, y, 16, state, C.TEXT if focused else C.TEXT_DIM, bg)
            D.text(scr, 246, y, 16, str(real)[:15], C.TEXT_OFF, bg)
            y += 40
        D.text(scr, 16, y + 6, 16, "咪头: %s" % self._mic_name(), C.TEXT_OFF)
        D.text(scr, 16, y + 28, 16, "auto=开机自启 on=现在打开 off=关闭", C.TEXT_DIM)
        D.text(scr, 16, y + 50, 16, "左右切状态，ok 执行", C.TEXT_DIM)


# ---------- 小说/音乐的公共部分 ----------
# 库目录：环境变量可覆盖（主机自测用）；板上就是 UDISK。
# 默认只扫这两个目录：以前把整个 /mnt/UDISK 也扫了，结果把现场调试留下的几十个 .txt
# 全当"小说"列出来了（板上实测 27 个）。宁可不扫，也不要一屏垃圾。
# 小说那一段已拆到 ui/pages_novel.py（见那边文件头的说明）；这里再导出，
# 保证 P.NovelPage / P.Book / P.text_cols / P.load_book ... 这些老引用不变。
from .pages_novel import (Book, BookPage, LINE_H, COL_W, LIB_DIRS, MARGIN, NOVEL_STATE,
                          NovelPage, SKIP_DIRS, _FileListPage, _pos_load, _pos_save,
                          book_per_page, book_readable, load_book, novel_size,
                          text_cols, wrap_columns)

def _version():
    try:
        with open(os.path.join(ROOT, "VERSION")) as f:
            return f.read().strip()
    except (OSError, IOError):
        return "-"


def _vin_fps():
    """两次采样算真实出帧速率（节点号会变也能算，见 ui/mpputil）。

    读不到（VIN debugfs 读默认关着 / 一个节点都没有）→ (None, {})。
    调用方要显示 "—"：**绝不能用 0.0 冒充"没在出帧"**（那是编造数据）。
    """
    from . import mpputil
    a = mpputil.vin_nodes()
    t0 = time.time()
    time.sleep(0.6)
    b = mpputil.vin_nodes()
    dt = max(0.05, time.time() - t0)
    if not a or not b:
        return None, {}
    d = sum(max(0, v - a.get(k, v)) for k, v in b.items())
    return d / dt, b


def apply_cfg(app, key, val):
    """把设置**真的**应用下去（只存文件不生效 = 假设置，2026-09-19 明确定过规矩）。

    目前只有两项，都对应板上真实接口：
      spk_vol  -> ALSA 控件 `DAC volume`（板上 amixer controls 实测 numid=9）
      cam_res  -> 预览采集分辨率：改 Preview.cfg 的 capture_w/h + 重算挖洞矩形，
                  重启预览才真正生效（VO 起流时就定了尺寸）
    """
    import subprocess
    if key == "spk_vol":
        try:
            rc = subprocess.call(["amixer", "-q", "sset", "DAC volume", str(val) + "%"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            app.toast("没有 amixer：%s" % e, warning=True)
            return
        app.toast("喇叭音量 %s%% %s" % (val, "已生效" if rc == 0 else "失败 rc=%d" % rc),
                  warning=(rc != 0))
        return
    if key == "bright":
        # 设置项已撤；这里保留一句提示，防止有人从别处写这个键把屏幕搞黑。
        app.toast("背光不可调（会黑屏），已忽略", warning=True)
        return
    if key == "font":
        from . import draw as _D
        from . import fontft
        if str(val) == "builtin":
            fontft.close()
            ok, why = False, "已切到内置点阵"
        else:
            ok, why = fontft.configure(str(val), force=True)
        _D.clear_caches()               # ★不清缓存的话屏上还是旧字体
        app.damage = None
        app.bars_dirty = True
        app.toast(("字体：%s" % why) if ok else ("回退内置点阵（%s）" % why),
                  warning=not ok)
        return
    if key == "music_mode":
        from . import audio as _au
        if _au.PLAYER.set_mode(str(val)):
            app.toast("播放模式：%s" % _au.MODE_LABELS.get(str(val), val))
        return
    if key in ("novel_size", "novel_lh", "novel_theme"):
        from . import pages_novel as _pn
        app.toast("阅读设置已保存（重新打开书生效）")
        _ = _pn
        return
    if key == "key_swap":
        app.cfg["key_swap"] = "1" if str(val) == "1" else "0"
        app.toast("方向键：%s" % ("已对调" if app.cfg["key_swap"] == "1" else "正常"))
        return
    if key == "cam_res":
        # 2026-11-29 用户定的规则：设置里改分辨率**只保存**，不立刻重启预览；
        # 真正生效是在下次进入相机页时（进页面按这个值起预览）。
        app.toast("已保存，进入相机页后生效（%s）" % val)
        return



def save_cfg(app):
    path = getattr(app, "cfg_path", None)
    if not path:
        return
    try:
        import json
        import tempfile
        d = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(prefix=".ui.cfg.", dir=d)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(app.cfg, f, ensure_ascii=False, indent=1)
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, path)
        except Exception:
            try: os.unlink(tmp)
            except OSError: pass
            raise
    except (OSError, IOError, ValueError) as e:
        print("settings: 保存配置失败: %s" % e)



def load_cfg(path):
    cfg = dict(DEFAULT_CFG)
    if not path:
        return cfg
    try:
        import json
        with open(path) as f:
            cfg.update(json.load(f))
    except (OSError, IOError, ValueError):
        pass
    # 2026-11-29 用户定的默认值：预览一半、拍照最高、录像一半。
    # 用 cfg_version 做一次性迁移（刷镜像不会清 UDISK，旧 ui.cfg 也要套上新默认）。
    try:
        ver = int(cfg.get("cfg_version", 1))
    except (TypeError, ValueError):
        ver = 1
    if ver < 2:
        cfg["cam_res"] = "360x640"
        cfg["photo_res"] = "720x1280"
        cfg["video_scale"] = "2"
        cfg["cfg_version"] = 2
    if ver < 3:
        # 2026-11-29 用户反馈：拍照最高分辨率经常内存不足 -> 默认一半
        cfg["photo_res"] = "360x640"
        cfg["cfg_version"] = 3
    if ver < 3:
        try:
            import json
            with open(path, "w") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
        except (OSError, IOError, ValueError):
            pass
    return cfg


# 阅读进度文件（哪个书读到第几行）。用原子替换写，别把文件写坏。
NOVEL_STATE = os.environ.get("V851S_NOVEL_STATE", "/mnt/UDISK/.novel_pos.json")




class MusicPage(_FileListPage):
    """音乐：列表 + 全局播放队列（自动连播/循环）+ 后台播放 + 时长/进度。

    按键：up/down 选曲；ok 播放/暂停；长按 ok 停止；
          长按 up/down 上一首/下一首；left/right 音量 -/+。
    """
    title = "音乐"
    EXTS = (".wav", ".mp3", ".m4a", ".flac")
    EMPTY_HINT = "提示：把音乐放到 /mnt/UDISK 下即可（支持 wav/mp3）"
    LIB = "/mnt/UDISK/.music_lib.json"

    def __init__(self, app):
        _FileListPage.__init__(self, app)
        self._t = 0.0
        self._dev = None
        self._durs = {}
        self._dirty = False
        self._load_lib()
        self._sync_queue()
        try:
            audio.PLAYER.set_mode(str(app.cfg.get("music_mode", "seq")))
        except Exception:
            pass

    # ---------- 曲库时长缓存 ----------
    def _load_lib(self):
        try:
            import json
            with open(self.LIB, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                self._durs = d
        except (OSError, IOError, ValueError):
            self._durs = {}

    def _save_lib(self):
        if not self._dirty:
            return
        try:
            import json
            tmp = self.LIB + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._durs, f)
            os.replace(tmp, self.LIB)
            self._dirty = False
        except (OSError, IOError):
            pass

    def _meta_of(self, full, size):
        """时长 + ID3 标签（title/artist），按路径缓存在 .music_lib.json。"""
        rec = self._durs.get(full) or {}
        if isinstance(rec, dict) and int(rec.get("size", -1)) == size and "title" in rec:
            return rec
        d = audio.PLAYER.duration(full)
        rec = {"size": size, "dur": round(d, 1), "title": "", "artist": ""}
        if full.lower().endswith(".mp3"):
            try:
                from . import id3
                t, a = id3.read_tags(full)
                rec["title"] = t
                rec["artist"] = a
            except Exception:
                pass
        self._durs[full] = rec
        self._dirty = True
        return rec

    def _dur_of(self, full, size):
        try:
            return float(self._meta_of(full, size).get("dur", 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _shown_name(self, full, name=None):
        """列表/状态栏显示名：ID3 歌名优先，其次文件名。

        缓存里还没有标签时顺手读一次（否则第一帧会先显示文件名、下一帧才变歌名）。
        """
        rec = self._durs.get(full) or {}
        t = str(rec.get("title") or "") if isinstance(rec, dict) else ""
        if not t and full:
            try:
                rec = self._meta_of(full, os.path.getsize(full))
                t = str(rec.get("title") or "")
            except (OSError, IOError):
                t = ""
        if t:
            a = str(rec.get("artist") or "")
            return "%s - %s" % (t, a) if a else t
        if name:
            return name
        return os.path.basename(full or "")

    def _fmt(self, s):
        s = int(max(0, s))
        return "%d:%02d" % (s // 60, s % 60)

    # ---------- 队列 ----------
    def _sync_queue(self):
        audio.PLAYER.set_queue([it[2] for it in self.items], audio.PLAYER.qidx)

    def _prefetch_next(self):
        """把下一首的开头读进 page cache，切歌时少等一点 IO（后台线程，不阻塞 UI）。"""
        try:
            nxt = self.focus + 1
            if nxt >= len(self.items):
                return
            path = self.items[nxt][2]

            def job():
                try:
                    with open(path, "rb") as f:
                        f.read(262144)
                except (OSError, IOError):
                    pass

            import threading as _th
            _th.Thread(target=job, daemon=True).start()
        except Exception:
            pass

    # ---------- 行显示 ----------
    def _row_text(self, item):
        _name, size, full = item
        dur = self._dur_of(full, size)
        if dur:
            return self._fmt(dur)
        return "%dk" % (size // 1024)

    def hints(self):
        pl = audio.PLAYER
        playing = pl.playing
        return {"back": ("返回", True),
                "ok": ("播放/暂停", bool(self.items)),
                "up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.items) - 1),
                "left": ("-5秒", playing), "right": ("+5秒", playing)}

    def enter(self):
        try:
            self.items = self._scan()
            self.focus = min(self.focus, max(0, len(self.items) - 1)) if self.items else 0
        except Exception:
            pass
        self._sync_queue()
        try:
            audio.PLAYER.set_mode(str(self.app.cfg.get("music_mode", "seq")))
        except Exception:
            pass
        # 没在播放时，焦点默认落到上次播放的曲目（断点记忆）
        try:
            st = audio.state_load()
            if (not audio.PLAYER.playing and not audio.PLAYER.proc
                    and st.get("path")):
                for i, it in enumerate(self.items):
                    if it[2] == st.get("path"):
                        self.focus = i
                        break
        except Exception:
            pass
        self.app.damage = None

    # ---------- 音量 ----------
    def _vol_step(self, d):
        app = self.app
        try:
            v = int(app.cfg.get("spk_vol", "40"))
        except ValueError:
            v = 40
        v = max(0, min(100, v + d * 10))
        app.cfg["spk_vol"] = str(v)
        save_cfg(app)
        apply_cfg(app, "spk_vol", str(v))
        app.toast("音量 %d%%" % v)
        app.damage = None

    # ---------- 按键 ----------
    def key(self, ev):
        app = self.app
        pl = audio.PLAYER
        if ev.action == "long" and ev.key == "up":
            self._sync_queue()
            if pl.prev():
                app.toast("上一首")
            app.damage = None
            return True
        if ev.action == "long" and ev.key == "down":
            self._sync_queue()
            if pl.next():
                self._prefetch_next()
                app.toast("下一首")
            app.damage = None
            return True
        if ev.action == "long" and ev.key == "ok":
            if pl.playing or pl.proc:
                pl.stop()
                app.toast("已停止")
            app.damage = None
            return True
        # 长按左右 = 音量；单击左右 = 快退/快进 5 秒
        if ev.action == "long" and ev.key in ("left", "right"):
            self._vol_step(-1 if ev.key == "left" else 1)
            return True
        if ev.action == "click" and ev.key in ("left", "right"):
            if pl.playing or pl.proc:
                d = -5 if ev.key == "left" else 5
                if pl.seek(d):
                    app.toast("快进 5 秒" if d > 0 else "快退 5 秒")
                else:
                    app.toast("这首歌不支持跳转", warning=True)
            else:
                app.toast("先按 ok 播放", warning=True)
            app.damage = None
            return True
        # 单击 ok：同一首=暂停/继续，不同的歌=切歌
        if ev.action == "click" and ev.key == "ok":
            if not self.items:
                return True
            self._sync_queue()
            name, _size, full = self.items[self.focus]
            if (pl.playing or pl.proc) and pl.path == full:
                if pl.paused:
                    pl.resume(); app.toast("继续播放")
                else:
                    pl.pause(); app.toast("已暂停")
            else:
                start = 0.0
                try:
                    start = audio.resume_pos(full)
                except Exception:
                    start = 0.0
                if pl.play_index(self.focus, start=start):
                    self._prefetch_next()
                    shown = self._shown_name(full, name)[:14]
                    if start > 0:
                        app.toast("从 %s 继续 %s" % (self._fmt(start), shown))
                    else:
                        app.toast("播放 %s" % shown)
                else:
                    app.toast(pl.msg, warning=True)
            app.damage = None
            return True
        return _FileListPage.key(self, ev)

    # ---------- 周期刷新/保存 ----------
    def tick(self, now):
        if now - self._t < 1.0:
            return
        self._t = now
        self._save_lib()
        if audio.PLAYER.playing:
            self.app.damage = None      # 进度条走动

    # ---------- 绘制 ----------
    def draw(self, scr):
        y = CONTENT_Y0 + 16
        pl = audio.PLAYER
        if not self.items:
            D.text(scr, 20, y, 16, "未找到音乐", C.TEXT_OFF)
            D.text(scr, 20, y + 30, 16, "扫过：/mnt/UDISK", C.TEXT_DIM)
            D.text(scr, 20, y + 60, 16, self.EMPTY_HINT, C.TEXT_DIM)
            return
        rows = max(6, (CONTENT_Y1 - (CONTENT_Y0 + 16) - 60) // 40)
        start = max(0, self.focus - (rows - 1))
        for i, item in enumerate(self.items[start:start + rows]):
            focused = (start + i == self.focus)
            playing = (pl.path == item[2])
            bg = C.FOCUS if focused else C.BG
            scr.rect(12, y - 4, W - 13, y + 32, bg)
            mark = "▶ " if playing else ("⏸ " if (playing and pl.paused) else "")
            col = C.TEXT if focused else (C.TEXT if playing else C.TEXT_DIM)
            D.text(scr, 20, y, 18,
                   _fit_px(mark + self._shown_name(item[2], item[0]), W - 150 - 24, 18),
                   col, bg)
            D.text(scr, W - 150, y, 18, self._row_text(item)[:14], C.TEXT_OFF, bg)
            y += 40
        # 底部：播放状态 + 进度条
        by = CONTENT_Y1 - 30
        if pl.playing or pl.proc:
            pos = pl.elapsed()
            dur = pl.dur or 0.0
            nm = self._shown_name(pl.path or "")[:16]
            st = "%s  %s" % (self._fmt(pos), self._fmt(dur) if dur else "--:--")
            D.text(scr, 20, by, 16, nm, C.TEXT_OFF)
            D.text(scr, W - 170, by, 16, st, C.TEXT_OFF)
            x0, x1 = 20, W - 20
            scr.hline(x0, x1, by + 18, C.LINE)
            if dur > 0:
                w = int((x1 - x0) * min(1.0, pos / dur))
                if w > 0:
                    scr.hline(x0, x0 + w, by + 18, C.TEXT)
            _mode = audio.MODE_LABELS.get(audio.PLAYER.mode, "")
            tail = "音量%s%% · %s · 长按左右调音量" % (self.app.cfg.get("spk_vol", "40"), _mode)
            D.text(scr, 20, CONTENT_Y1 - 8, 12, tail, C.TEXT_OFF)
        else:
            try:
                vol = int(self.app.cfg.get("spk_vol", "40"))
            except ValueError:
                vol = 40
            _mode = audio.MODE_LABELS.get(audio.PLAYER.mode, "")
            D.text(scr, 20, CONTENT_Y1 - 28, 16,
                   "共 %d 首 · 音量 %d%% · %s" % (len(self.items), vol, _mode), C.TEXT_OFF)




# ---- 字体选项（设置里"界面字体"那一行）----
FONT_LABEL_HINT = {
    "v851s-cjk": "黑体", "song-uming": "宋体", "kai-ukai": "楷体",
    "uming": "宋体(明体)", "ukai": "楷体",
    "NotoSansCJK-Regular": "黑体(Noto)", "NotoSansCJK-Bold": "黑体粗",
    "wqy-zenhei": "文泉驿黑体", "wqy-microhei": "文泉驿微米黑",
}


def _font_short(stem):
    return FONT_LABEL_HINT.get(stem, stem[:12])


def _font_choices():
    """只列**全套中文字体**（黑/宋/楷…）。拉丁伴字体、内置点阵不再出现在选择里。

    值存短名（v851s-cjk/song-uming/kai-ukai），resolve_font() 会解析成文件路径。
    """
    prefer = ("v851s-cjk", "song-uming", "kai-ukai")
    stems, show = [], {}
    try:
        from . import fontft
        for p in fontft.scan_fonts():
            stem = os.path.splitext(os.path.basename(p))[0]
            low = stem.lower()
            if ("latin" in low) or low.startswith(("dejavu", "liberation")):
                continue          # 拉丁伴字体不是"界面字体"
            if stem in show:
                continue
            stems.append(stem)
            show[stem] = FONT_LABEL_HINT.get(stem, _font_short(stem))
    except Exception:
        pass
    ordered = [x for x in prefer if x in stems] + [x for x in stems if x not in prefer]
    if not ordered:               # 一个字体都没有：退回随镜像字体
        ordered = ["auto"]
        show["auto"] = "随镜像字体"
    return tuple(ordered), show


# 背光硬下限（百分比）：本屏在低占空比下看起来就是黑屏，绝不能写更低
MIN_BRIGHT_PCT = 40


def _bright_status():
    """设置里"当前背光"那行：从 /dev/disp 真读回来。"""
    if not bl.available():
        return "读不到（没有 /dev/disp）"
    v = bl.get()
    return "读不到" if v is None else ("%s（%d/255）" % (bl.as_percent(v), v))


def _font_status():
    """"当前字体"那行显示的真值：真字体名字，或回退点阵的原因。"""
    try:
        from . import fontft
        if fontft.is_active():
            lab = fontft.font_label().split(" | ")[0]     # 只显示字体名，别把路径塞进去
            return lab[:22] + ("…" if len(lab) > 22 else "")
        return "内置点阵（%s）" % fontft.font_label()[:18]
    except Exception as e:
        return "内置点阵（fontft 不可用: %s）" % e


_FONT_OPTS, _FONT_SHOW = _font_choices()


# 设置树：**只留真实项**（录像/拍照/显示/存储 里那些写死的假值已随功能一起删掉，
# 2026-09-19）。测不到真值的项不要写进来 —— 界面上不放占位数据。
SETTINGS_TREE = (
    ("相机", (
        {"label": "预览分辨率", "kind": "value", "key": "cam_res",
         "opts": ("360x640", "480x854", "720x1280")},
    )),
    # ⚠️ 2026-09-20："屏幕背光"设置**已撤掉**。实测这块屏的可用范围很窄
    # （dts 默认 150 正常，但 255/100% 会整屏黑 —— 用户"调一下显示就黑屏"就是这么来的）
    # 这种东西不该暴露给用户，背光交给 dts 默认值即可。排障时可用
    # ui/backlight.py（SSH 里 python3 -m ui.backlight）把值写回 150。
    ("小说", (
        {"label": "正文字号", "kind": "value", "key": "novel_size",
         "opts": ("16", "18", "20", "22", "24", "28")},
        {"label": "行距", "kind": "value", "key": "novel_lh",
         "opts": ("0", "1", "2"), "show": {"0": "紧凑", "1": "标准", "2": "宽松"}},
        {"label": "阅读主题", "kind": "value", "key": "novel_theme",
         "opts": ("0", "1", "2"), "show": {"0": "深色", "1": "米白", "2": "护眼"}},
        {"label": "字号说明", "kind": "info", "value": "仅真字体生效；点阵只有 16/24"},
    )),
    ("字体", (
        {"label": "界面字体", "kind": "value", "key": "font",
         "opts": _FONT_OPTS, "show": _FONT_SHOW},
        {"label": "当前字体", "kind": "info", "fn": _font_status},
    )),
    ("音频", (
        {"label": "喇叭音量", "kind": "value", "key": "spk_vol",
         "opts": ("0", "25", "50", "75", "100")},
        {"label": "播放模式", "kind": "value", "key": "music_mode",
         "opts": ("seq", "one", "shuffle"),
         "show": {"seq": "顺序", "one": "单曲循环", "shuffle": "随机"}},
        {"label": "咪头(录音)", "kind": "info", "value": "在 系统 页试录检测"},
    )),
    # 2026-11-27 用户反馈：key_swap 之前只有配置项、设置里没入口，补上
    ("按键", (
        {"label": "方向键", "kind": "value", "key": "key_swap",
         "opts": ("0", "1"), "show": {"0": "正常", "1": "对调"}},
    )),
    ("系统", (
        {"label": "关于本机", "kind": "sub", "action": "about"},
        {"label": "恢复默认设置", "kind": "sub", "action": "reset"},
        {"label": "清理缩略图缓存", "kind": "sub", "action": "clear_thumbs"},
    )),
)


GROUP_SUMMARY = {"相机": ("cam_res",), "小说": ("novel_size", "novel_lh", "novel_theme"),
                 "字体": ("font",), "音频": ("spk_vol", "music_mode"),
                 "按键": ("key_swap",), "系统": ()}
GROUP_ICON = {"相机": I.CAMERA, "小说": I.SLIDERS,
               "字体": I.SLIDERS, "音频": I.SLIDERS, "按键": I.SLIDERS,
               "系统": I.SLIDERS}



class SettingsPage(Page):
    """设置一级页：分组列表。

    ★2026-11-27 用户定的规则：
      * **只有一项可调**的分组（相机/字体/按键）→ 一级页就能左右调值（右侧显示 "< 值 >"）；
      * **有多项**的分组（小说/音频）→ 一级页不显示摘要信息，右侧只显示 ">"，
        左右不动作，进去子页再调（避免"按左右把字号改了"的冲突）。
    """
    title = "设置"

    def __init__(self, app):
        Page.__init__(self, app)
        items = []
        self._specs = {}
        for name, _sub in SETTINGS_TREE:
            values = [sp for sp in _sub if sp.get("kind") == "value"]
            if len(values) == 1:
                spec = values[0]
                self._specs[name] = spec
                show = spec.get("show", {}) or {}
                cur = str(app.cfg.get(spec["key"], spec["opts"][0]))
                items.append({"label": name, "kind": "value",
                              "value": str(show.get(cur, cur)),
                              "icon": GROUP_ICON.get(name), "icon_big": True})
            else:
                # 多项分组：不显示摘要，只留 ">"（ListView 的 sub 行会画成 " >"）
                items.append({"label": name, "kind": "sub", "value": "",
                              "icon": GROUP_ICON.get(name), "icon_big": True})
        self.list = ListView(items)

    def enter(self):
        # 缓存页回到前台：按最新 cfg 重建列表
        try:
            SettingsPage.__init__(self, self.app)
        except Exception:
            pass

    def _hints(self):
        it = self.list.items[self.list.focus]
        inline = (it.get("kind") == "value")
        return {"ok": ("进入", True), "back": ("返回", True),
                "up": ("上移", self.list.focus > 0),
                "down": ("下移", self.list.focus < len(self.list.items) - 1),
                "left": ("改值", inline), "right": ("改值", inline)}

    def hints(self):
        return self._hints()

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            app.pop()
            return True
        it = self.list.items[self.list.focus]
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            if it.get("kind") == "value":
                self._cycle_inline(-1 if ev.key == "left" else 1)
            return True           # 多项分组：左右无动作（进去子页调）
        if ev.action == "click" and ev.key == "ok":
            group = it["label"]
            app.push(SettingsSubPage(app, group))
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            self._move(-1 if ev.key == "up" else 1)
            return True
        return False

    def _cycle_inline(self, delta):
        """只有一项可调的分组：一级页左右直接改值。"""
        app = self.app
        group = self.list.items[self.list.focus]["label"]
        spec = self._specs.get(group)
        if spec is None:
            return False
        opts = spec["opts"]
        cur = str(app.cfg.get(spec["key"], opts[0]))
        idx = list(opts).index(cur) if cur in opts else 0
        app.cfg[spec["key"]] = opts[(idx + delta) % len(opts)]
        save_cfg(app)
        apply_cfg(app, spec["key"], app.cfg[spec["key"]])
        show = spec.get("show", {}) or {}
        self.list.items[self.list.focus]["value"] = str(
            show.get(app.cfg[spec["key"]], app.cfg[spec["key"]]))
        ry = self.list.row_y0(CONTENT_Y0, title=self.title)
        app.damage = [self.list.hit_rect(self.list.focus, ry)]
        return True

    def _move(self, d):
        """移动焦点：只让"旧焦点行 + 新焦点行"变脏（局部刷新）。"""
        old_focus = self.list.focus
        old_top = self.list.top
        if self.list.move(d, CONTENT_Y0, CONTENT_Y1):
            ry = self.list.row_y0(CONTENT_Y0, title=self.title)
            if self.list.top != old_top:      # 发生滚动 -> 整帧重绘
                self.app.damage = None
            else:
                self.app.damage = [self.list.hit_rect(old_focus, ry),
                                   self.list.hit_rect(self.list.focus, ry)]

    def redraw(self, scr, rect):
        x0, y0, x1, y1 = rect
        ry = self.list.row_y0(CONTENT_Y0, title=self.title)
        rows = self.list.visible_rows(ry, CONTENT_Y1)
        for i in range(self.list.top, min(len(self.list.items), self.list.top + rows)):
            _rx0, rry0, _rx1, rry1 = self.list.hit_rect(i, ry)
            if rry1 < y0 or rry0 > y1:
                continue
            self.list.draw_row(scr, i, ry)

    def draw(self, scr):
        self.list.draw(scr, CONTENT_Y0, CONTENT_Y1, title="设置")

class SettingsSubPage(Page):
    """二级设置页：value 行左右改值，sub 行进入动作/子页，info 行只显示。"""

    def __init__(self, app, group="录像"):
        Page.__init__(self, app)
        self.group = group
        self.title = group               # 状态栏显示分组名（否则是框架默认的"页面"）
        self.spec = dict(SETTINGS_TREE)[group]
        self.list = ListView(self._make_items())

    def _make_items(self):
        app = self.app
        items = []
        for spec in self.spec:
            kind = spec["kind"]
            row = {"label": spec["label"], "enabled": spec.get("enabled", True)}
            if kind == "value":
                row["kind"] = "value"
                cur = app.cfg.get(spec["key"], spec["opts"][0])
                row["value"] = str(spec.get("show", {}).get(cur, cur))
            elif kind == "info":
                row["kind"] = "info"
                fn = spec.get("fn")
                if callable(fn):
                    row["value"] = str(fn())
                else:
                    row["value"] = str(spec.get("value", app.cfg.get(spec.get("key"), "-")))
            else:
                row["kind"] = "sub"
                row["value"] = ""            # 显示 " >" 表示可进入
                row["action"] = spec.get("action")
            items.append(row)
        return items

    def cur_spec(self):
        return self.spec[self.list.focus]

    def hints(self):
        spec = self.cur_spec()
        editable = (spec["kind"] == "value")
        return {"ok": ("进入" if spec["kind"] == "sub" else ("改值" if editable else None),
                       spec["kind"] in ("sub", "value")),
                "back": ("返回", True),
                "left": ("改值", editable), "right": ("改值", editable),
                "up": ("上移", self.list.focus > 0),
                "down": ("下移", self.list.focus < len(self.list.items) - 1)}

    def _cycle(self, delta):
        spec = self.cur_spec()
        if spec["kind"] != "value":
            return False
        opts = spec["opts"]
        cur = str(self.app.cfg.get(spec["key"], opts[0]))
        idx = list(opts).index(cur) if cur in opts else 0
        self.app.cfg[spec["key"]] = opts[(idx + delta) % len(opts)]
        self.list.items = self._make_items()
        save_cfg(self.app)
        apply_cfg(self.app, spec["key"], self.app.cfg[spec["key"]])   # ★真生效
        return True

    def _do_action(self, action):
        app = self.app
        if action == "about":
            app.push(AboutPage(app))
        elif action == "format":
            app.show_modal(ModalBox("格式化存储卡", "将删除卡内所有文件，无法恢复",
                                    ("是", "否"), focus=1), self._on_format)
        elif action == "reset":
            app.show_modal(ModalBox("恢复默认设置", "所有设置将回到出厂默认值",
                                    ("是", "否"), focus=1), self._on_reset)
        elif action == "clear_thumbs":
            self._clear_thumbs()

    def _clear_thumbs(self):
        import glob as _glob
        n = size = 0
        for f in _glob.glob("/mnt/UDISK/.thumb_cache/*"):
            try:
                size += os.path.getsize(f)
                os.unlink(f)
                n += 1
            except OSError:
                pass
        try:
            GalleryPage._cache_cleaned = True
        except Exception:
            pass
        self.app.toast("已清理 %d 个缩略图缓存（%.1fMB）" % (n, size / 1048576.0))

    def _on_format(self, ok):
        if ok:
            self.app.toast("格式化完成（原型不执行实际擦除）", warning=True)

    def _on_reset(self, ok):
        if ok:
            self.app.cfg.update(DEFAULT_CFG)
            self.list.items = self._make_items()
            save_cfg(self.app)
            self.app.toast("已恢复默认设置")

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            save_cfg(app)
            app.pop()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            self._move(-1 if ev.key == "up" else 1)
            return True
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            if self._cycle(-1 if ev.key == "left" else 1):
                self.app.damage = [self._row_rect(self.list.focus)]   # 只重画这一行
            return True
        if ev.action == "click" and ev.key == "ok":
            spec = self.cur_spec()
            if spec["kind"] == "sub":
                self._do_action(spec.get("action"))
            elif spec["kind"] == "value":
                if self._cycle(1):
                    self.app.damage = [self._row_rect(self.list.focus)]
            return True
        return False

    def _row_rect(self, index):
        # ★必须带上 title：本页是按 title=self.group 画的，少传标题高度会让行矩形整体
        # 偏上一条，旧焦点行永远刷不到 -> 屏幕上出现巨大拖影（2026-09-19 实测踩过）。
        ry = self.list.row_y0(CONTENT_Y0, title=self.group)
        return self.list.hit_rect(index, ry)

    def _move(self, d):
        old_focus = self.list.focus
        old_top = self.list.top
        if self.list.move(d, CONTENT_Y0, CONTENT_Y1):
            if self.list.top != old_top:
                self.app.damage = None
            else:
                self.app.damage = [self._row_rect(old_focus),
                                   self._row_rect(self.list.focus)]

    def redraw(self, scr, rect):
        x0, y0, x1, y1 = rect
        ry = self.list.row_y0(CONTENT_Y0, title=self.group)   # ★同上：必须带 title
        rows = self.list.visible_rows(ry, CONTENT_Y1)
        for i in range(self.list.top, min(len(self.list.items), self.list.top + rows)):
            _rx0, rry0, _rx1, rry1 = self.list.hit_rect(i, ry)
            if rry1 < y0 or rry0 > y1:
                continue
            self.list.draw_row(scr, i, ry)

    def draw(self, scr):
        self.list.draw(scr, CONTENT_Y0, CONTENT_Y1, title=self.group)


class DiagPage(Page):
    """诊断页：实时看版本/运行时长/内存/磁盘/VIN 出帧速率 + 几个维护动作。

    为什么要它：这块板子最麻烦的是"相机不出帧"，而 VIN 各节点的帧计数是**唯一真信号**
    （`mpputil.vin_nodes()`，节点号还会在 vi0/vi8/vi12 之间变）。以前只能 SSH 上去看
    /sys/kernel/debug/mpp/vi；现在屏上就能看实时帧率，判断"预览到底有没有在出帧"。
    """
    title = "诊断"
    animated = True                     # 定时刷新（只在本页可见时才画）
    ACTIONS = ("重起预览", "重启界面", "进入命令行", "清空日志", "返回")

    def __init__(self, app):
        Page.__init__(self, app)
        self.focus = 0
        self._last_t = 0.0
        self._prev = {}                 # 上次各 VIN 节点计数
        self._fps = None                # None = 读不到（不编造成 0.0）
        self._snap = self._read()

    # ---------- 数据 ----------
    def _read(self):
        """读一屏数据（host 上跑也不会炸：所有读取都兜底）。"""
        d = {}
        try:
            with open("/proc/uptime") as f:
                up = float(f.read().split()[0])
            d["uptime"] = "%02d:%02d:%02d" % (up // 3600, (up % 3600) // 60, up % 60)
        except Exception:
            d["uptime"] = "-"
        try:
            mi = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, _, v = line.partition(":")
                    mi[k] = int(v.split()[0])
            d["mem"] = "%.0fM/%.0fM" % ((mi["MemTotal"] - mi["MemAvailable"]) / 1024.0,
                                        mi["MemTotal"] / 1024.0)
        except Exception:
            d["mem"] = "-"
        try:
            st = os.statvfs("/mnt/UDISK")
            d["disk"] = "%.1fG/%.1fG" % (st.f_bavail * st.f_frsize / 1073741824.0,
                                         st.f_blocks * st.f_frsize / 1073741824.0)
        except Exception:
            d["disk"] = "-"
        try:
            with open(os.path.join(ROOT, "VERSION")) as f:
                d["ver"] = f.read().strip()
        except Exception:
            d["ver"] = "-"
        try:
            from . import mpputil
            nodes = mpputil.vin_nodes()
        except Exception:
            nodes = {}
        d["vin"] = nodes
        now = time.time()
        if self._prev and now > self._last_t:
            delta = sum(max(0, v - self._prev.get(k, v)) for k, v in nodes.items())
            dt = now - self._last_t
            if dt > 0.2:
                d["fps"] = delta / dt
        self._prev = dict(nodes)
        self._last_t = now
        d.setdefault("fps", self._fps)
        self._fps = d["fps"]
        app = self.app
        d["preview"] = "预览中" if app.preview_on else "预览停"
        if app.rec.state in ("starting", "recording", "waiting", "resetting"):
            d["rec"] = "录像中(%s)" % app.rec.state
        else:
            d["rec"] = app.rec.state
        return d

    # ---------- 交互 ----------
    def hints(self):
        return {"up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.ACTIONS) - 1),
                "ok": ("执行", True), "back": ("返回", True)}

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            app.pop()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(len(self.ACTIONS) - 1, self.focus + d))
            app.damage = None           # 焦点行变化 -> 直接整帧重绘（本页很轻）
            return True
        if ev.action == "click" and ev.key == "ok":
            self._run(self.ACTIONS[self.focus])
            return True
        return False

    def _run(self, what):
        if what == "返回":
            self.app.pop()
        else:
            maint_run(self.app, what)

    # ---------- 绘制 ----------
    def tick(self, now):
        snap = self._read()
        if snap != self._snap:          # 只有真的变了才重绘（省 CPU）
            self._snap = snap
            self.app.damage = None

    def draw(self, scr):
        s = self._snap
        vin = s["vin"] or {}
        vin_txt = " ".join("%s=%s" % (k, v) for k, v in sorted(vin.items())) or "(读不到)"
        lines = (
            ("版本", s["ver"]),
            ("运行", s["uptime"]),
            ("内存", s["mem"] + "（已用/总）"),
            ("磁盘", s["disk"] + "（可用/总）"),
            ("出帧", ("%.1f fps" % s["fps"]) if s["fps"] is not None else "—（未读 VIN）"),
            ("VIN", vin_txt),
            ("后端", "%s / %s" % (s["preview"], s["rec"])),
            ("日志", LOG_PATH),
        )
        y = CONTENT_Y0 + 12
        for k, v in lines:
            D.text(scr, 20, y, 16, k, C.TEXT_DIM)
            D.text(scr, 96, y, 16, str(v)[:26], C.TEXT)
            y += 30
        y += 6
        scr.hline(20, W - 21, y - 8, C.LINE)
        D.text(scr, 20, y, 16, "维护", C.TEXT_DIM)
        y += 30
        for i, label in enumerate(self.ACTIONS):
            focused = (i == self.focus)
            bg = C.FOCUS if focused else C.PANEL
            scr.rect(20, y - 4, W - 21, y + 30, bg)
            if focused:
                scr.rect(20, y - 4, 23, y + 30, C.FOCUS_EDGE)
            D.text(scr, 40, y, 16, label, C.TEXT if focused else C.TEXT_DIM, bg)
            y += 40


class AboutPage(Page):
    """关于本机：版本/内存/存储/温度/预览/播放器等真值（读不到显示 -）。"""
    title = "关于"

    def hints(self):
        return {"back": ("返回", True), "ok": ("返回", True)}

    def key(self, ev):
        if ev.action == "click" and ev.key in ("back", "ok"):
            self.app.pop()
            return True
        return False

    def _rows(self):
        rows = [("版本", _version())]
        try:
            up = float(open("/proc/uptime").read().split()[0])
            rows.append(("运行", "%dd %02d:%02d:%02d" % (
                up // 86400, (up % 86400) // 3600, (up % 3600) // 60, up % 60)))
        except Exception:
            rows.append(("运行", "-"))
        try:
            mi = {}
            for line in open("/proc/meminfo"):
                k, _, v = line.partition(":")
                mi[k] = int(v.split()[0])
            rows.append(("内存", "可用 %.0fM / 总 %.0fM" % (
                mi["MemAvailable"] / 1024.0, mi["MemTotal"] / 1024.0)))
        except Exception:
            rows.append(("内存", "-"))
        try:
            st = os.statvfs("/mnt/UDISK")
            rows.append(("UDISK", "可用 %.1fG / 总 %.1fG" % (
                st.f_bavail * st.f_frsize / 1073741824.0,
                st.f_blocks * st.f_frsize / 1073741824.0)))
        except Exception:
            rows.append(("UDISK", "-"))
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                rows.append(("温度", "%.1f C" % (int(f.read().strip()) / 1000.0)))
        except Exception:
            rows.append(("温度", "-"))
        try:
            app = self.app
            rows.append(("预览", "运行中" if app.preview_on else "未启用"))
        except Exception:
            rows.append(("预览", "-"))
        try:
            ctrl = "/usr/bin/mjpegplay_ctrl"
            rows.append(("播放器", "带控制/进度条" if os.path.exists(ctrl) else "基础版"))
        except Exception:
            rows.append(("播放器", "-"))
        rows.append(("屏幕", "480x800 MIPI-DSI"))
        rows.append(("硬件", "V851S / sun8iw21p1 / 64MB"))
        return rows

    def draw(self, scr):
        D.text(scr, 24, CONTENT_Y0 + 18, 24, "关于本机", C.TEXT)
        scr.hline(24, W - 25, CONTENT_Y0 + 56, C.LINE)
        y = CONTENT_Y0 + 72
        for k, v in self._rows():
            D.text(scr, 24, y, 16, k, C.TEXT_DIM)
            D.text(scr, 150, y, 16, str(v)[:24], C.TEXT)
            y += 32
        D.text(scr, 24, y + 10, 16, "back / ok 返回", C.TEXT_OFF)


PAGES = {
    "home": HomePage,
    "camera": CameraPage,
    "gallery": GalleryPage,
    "system": SystemPage,
    "boot": BootPage,             # 保留给 --page boot 调试（主页已并入系统页）
    "novel": NovelPage,
    "music": MusicPage,
    "network": NetworkPage,
    "wifi": NetworkPage,          # 兼容旧名字（--page wifi / 书签）
    "settings": SettingsPage,
    "diag": DiagPage,
    "about": AboutPage,
}


def make_page(name, app):
    if name in ("settings.录像", "settings.拍照", "settings.显示",
                "settings.存储", "settings.系统"):
        return SettingsSubPage(app, name.split(".", 1)[1])
    if name not in PAGES:
        raise KeyError("未知页面 '%s'，可用: %s" % (name, ", ".join(sorted(PAGES))))
    return PAGES[name](app)
