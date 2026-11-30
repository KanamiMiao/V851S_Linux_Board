# -*- coding: utf-8 -*-
"""UIApplication：页面栈 + 全局键分发 + 渲染循环 + 全局状态栏/提示栏/遮罩。

绘制顺序：当前页 -> 快捷菜单(若有) -> 提示栏 -> 状态栏 -> Toast -> 模态框
键分派顺序：模态框 -> 快捷菜单 -> 当前页（与视觉层级一致）
"""
import os
import time

from . import colors as C
from . import draw as D
from . import mpputil
# 内存水位：低于它就主动停预览（宁可没画面，也别让内核 OOM 杀进程）
MEM_FLOOR_KB = 6000


def _mem_available_kb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1])
    except (OSError, IOError, ValueError, IndexError):
        pass
    return None


class NullRec(object):
    """录像功能已下线（2026-09-19）：拖着一个空实现，让状态栏等旧代码不需要大改。

    为什么下线：预览/录像/拍照要轮流独占同一颗 VIN，每次切换都要赌能不能再开流
    （板上 54MB 内存下还会被内核 OOM 杀样本 -> D 状态占死 VIN），bug 无穷。
    现在的产品形态只保留"实时预览"，为以后的 NPU 物体识别做基础。
    """

    def __init__(self, *a, **kw):
        self.state = "none"
        self.msg = "录像功能已下线"
        self.bytes = 0
        self.path = None
        self.cfg = {"mode": "none", "out_dir": "/mnt/UDISK/DCIM"}

    @property
    def active(self):
        return False

    def start(self, *a, **kw):
        return None

    def poll(self, *a, **kw):
        return self.state

    def stop(self, *a, **kw):
        return {"ok": False, "path": None, "bytes": 0, "secs": 0.0, "msg": self.msg}

    def status(self):
        return {"mode": "none", "state": self.state, "msg": self.msg, "path": None,
                "bytes": 0, "attempt": 0, "active": False}

    def close(self):
        pass
from .widgets import (StatusBar, HintBar, ModalBox, Toast,
                      CONTENT_Y0, CONTENT_Y1, STATUS_H, HINT_Y0, W, H)


GUI_ERR_LOG = "/mnt/UDISK/gui_err.log"
GUI_ERR_MAX = 256 * 1024          # 256KB，超过就轮转一份 .1


def log_err(text):
    """把异常信息追加到 gui_err.log；文件过大时轮转（保留一份 .1）。"""
    try:
        import os as _os
        try:
            if _os.path.getsize(GUI_ERR_LOG) > GUI_ERR_MAX:
                bak = GUI_ERR_LOG + ".1"
                try:
                    _os.replace(GUI_ERR_LOG, bak)
                except OSError:
                    open(GUI_ERR_LOG, "w").close()
        except OSError:
            pass
        with open(GUI_ERR_LOG, "a") as f:
            f.write(text)
            if not text.endswith("\n"):
                f.write("\n")
    except (OSError, IOError):
        pass


class Page(object):
    """页面基类：只需实现 hints() / key() / draw()，可选 tick()。"""
    title = "页面"

    def __init__(self, app):
        self.app = app

    def enter(self):
        pass

    def leave(self):
        pass

    def hints(self):
        """返回 {键: (标签 或 None, 是否可用)}，缺省 = 不可用（画暗灰）。"""
        return {}

    def key(self, ev):
        return False

    def tick(self, now):
        pass

    def redraw(self, scr, rect):
        """局部重绘：把 rect 区域重画一遍。

        默认实现 = 整页重画（内容会覆盖 rect 区域，未变区域重画结果一致，
        因此只 blit rect 也不会花屏）。子类可实现更省的版本。
        """
        self.draw(scr)

    def draw(self, scr):
        pass


class App(object):
    def __init__(self, screen, keypad, cfg=None, recorder=None, preview=None,
                 still=None):
        self.scr = screen
        self.keys = keypad
        self.rec = recorder if recorder is not None else NullRec()
        self.preview = preview            # ui.preview.Preview 或 None
        self.still = still                # ui.still.Still（真拍照）或 None
        self.photo_state = "idle"         # idle/shooting
        self.photo_shot = None            # 后台拍照线程
        self.last_photo = None            # 最近一张的 dict(ok,path,bytes,secs,msg)
        self.preview_on = False           # 预览进程"应该"在跑 -> 页面画透明洞
        self.preview_warned = False
        self.preview_tries = 0            # 自动重试次数（起流有概率不出帧）
        self.preview_retry_at = 0.0
        self.preview_gave_up = False      # 自动重试用完、已放弃（相机页据此给醒目提示）
        self.preview_starts = 0           # 本次会话成功开流次数（诊断/相机页显示）
        self.preview_last_error = ""      # 最近一次失败原因（真值，不编造）
        self.preview_reset = None         # VIN 复位线程（mpputil.VinReset）
        self.screen_taken = False   # True = 外部程序（相册查看器）接管屏幕，UI 不绘制
        self.stack = []
        self.menu = None            # 快捷菜单 / 系统菜单等浮层
        self.modal = None
        self.modal_cb = None
        self._modal_bg = None            # 弹窗打开前的内容区快照（关闭时快速还原）
        self._modal_overlay_pending = False
        self.toasts = []
        self.running = True
        self.exit_reason = None
        self.rec_start = None
        self.paused = False
        self.blink = 0
        self.cfg = cfg or {}
        self.damage = None          # None=需要整帧重绘；list=只重画这些矩形（局部刷新）
        self.bars_dirty = False     # 状态栏/提示栏内容是否变化
        self._blitted = False       # 局部刷新时已就地刷屏，loop 里不必再整屏 blit
        self.log_path = None        # --log：按键日志文件
        self.trace = False          # --trace：逐帧记录（整帧/局部 + 刷了哪几块）
        self.state = {
            # 状态栏由当前页面驱动（见 _sync_status）。★别在这里写"录像/1280x720"这类
            # 默认值：录像已下线，而且小说/音乐/设置这些页不会自己改状态栏，
            # 结果就是屏幕上挂着"录像 1280x720 30fps"（2026-09-20 实测踩到）。
            "mode": "home",
            "mode_label": "喵喵派",
            "params": "",
            "sd": "ok",
            "battery": 78,
            "recording": False,
            "elapsed": "00:00:00",
            "remaining": "",
            "blink": 0,
            "warn": False,
        }
        self.state.update({
            "rec_state": "idle",        # idle/starting/recording/stopping/done/failed
            "rec_msg": "",
            "rec_bytes": 0,
            "preview": False,           # 预览进程在跑（页面据此挖透明洞）
        })
        self.stats = {"draw_ms": 0.0, "frames": 0, "events": 0}

    # ---------- 页面栈 ----------
    def _sync_status(self, page):
        """状态栏标题 = 当前页面的 title（在 enter() 之前设，页面可再覆盖）。

        为什么放在框架里：页面有十几个，靠每页自己记得改状态栏必然漏——漏了就出现
        "小说页顶着录像 1280x720" 这种自相矛盾的显示。
        """
        t = getattr(page, "title", None)
        if t:
            self.state["mode_label"] = t
        self.state["mode"] = "page"
        self.state["params"] = ""
        self.state["recording"] = False

    def push(self, page):
        if isinstance(page, type):
            page = page(self)
        self.stack.append(page)
        self._sync_status(page)
        page.enter()
        self.bars_dirty = True
        return page

    def push_cached(self, cls):
        """页面实例缓存：主页里的"设置/相册/音乐/小说/系统/网络"重复进入时复用实例，
        省掉每次重新扫描文件/重建列表；进入和返回时都会调 enter() 刷新数据。"""
        cache = getattr(self, "_page_cache", None)
        if cache is None:
            cache = self._page_cache = {}
        page = cache.get(cls)
        if page is None:
            page = cls(self)
            page._page_cached = True
            cache[cls] = page
        self.push(page)
        return page

    def pop(self, n=1):
        for _ in range(n):
            if len(self.stack) <= 1:
                break
            self.stack.pop().leave()
        top = self.page()
        if top is not None and getattr(top, "_page_cached", False):
            try:
                top.enter()          # 缓存页回到前台：刷新数据（新文件/新设置）
            except Exception as e:
                try:
                    log_err("cached enter: %r" % e) if False else None
                except Exception:
                    pass
        return top

    def set_root(self, page):
        while self.stack:
            self.stack.pop().leave()
        return self.push(page)

    def page(self):
        return self.stack[-1] if self.stack else None

    # ---------- 浮层 ----------
    def open_menu(self, menu):
        self.menu = menu
        menu.enter()

    def close_menu(self):
        if self.menu:
            self.menu.leave()
            self.menu = None

    def _snap_content(self):
        """保存内容区像素（弹窗打开前），关闭时直接还原，省一次整页重绘。"""
        try:
            scr = self.scr
            x0, y0, x1, y1 = 0, CONTENT_Y0, scr.w - 1, CONTENT_Y1
            n = (x1 - x0 + 1) * 4
            rows = []
            for y in range(y0, y1 + 1):
                o = (y * scr.w + x0) * 4
                rows.append(bytes(scr.buf[o:o + n]))
            return (y0, y1, b"".join(rows))
        except Exception:
            return None

    def _restore_content(self, snap):
        try:
            scr = self.scr
            y0, y1, data = snap
            n = scr.w * 4
            for k, y in enumerate(range(y0, y1 + 1)):
                o = y * n
                scr.buf[o:o + n] = data[k * n:(k + 1) * n]
            return True
        except Exception:
            return False

    def show_modal(self, box, on_result=None):
        self._modal_bg = self._snap_content()
        self.modal = box
        self.modal_cb = on_result
        self._modal_overlay_pending = True
        self.damage = None          # 弹窗出现：只叠 dim + 画框（背景用现成的一帧）

    def close_modal(self, result=None):
        cb = self.modal_cb
        self.modal = None
        self.modal_cb = None
        self._modal_overlay_pending = False
        restored = False
        if self._modal_bg is not None:
            restored = self._restore_content(self._modal_bg)
            self._modal_bg = None
        if restored:
            try:
                self.scr.blit((0, CONTENT_Y0, self.scr.w - 1, CONTENT_Y1))
                self._blitted = True
            except Exception:
                pass
            self.damage = []        # 局部路径：不重画页面（已就地刷回）
        else:
            self.damage = None
        if cb:
            cb(result)

    def toast(self, msg, warning=False, duration=1.8):
        # 2026-11-27：提示也落日志（远程排障时"屏幕上报了什么错"能直接查到）
        try:
            print("[toast]%s %s" % ("!WARN" if warning else "", msg))
        except Exception:
            pass
        t = Toast(msg, duration=duration, warning=warning)
        t.start(time.time())
        self.toasts.append(t)
        if len(self.toasts) > 2:
            self.toasts.pop(0)
        return t

    # ---------- 录像状态 ----------
    def preview_visible(self):
        """页面是否该把预览矩形挖成透明洞（预览真的在跑时才挖）。"""
        return bool(self.preview is not None and self.preview_on
                    and not self.state["recording"])

    def preview_rect(self):
        return self.preview.rect if self.preview is not None else None

    def _led_mode(self, mode):
        """状态灯语义：idle / preview / error（由 statusled 线程读取）。"""
        try:
            with open("/tmp/led_mode", "w") as f:
                f.write(mode)
        except (OSError, IOError):
            pass

    def preview_suspend(self):
        if self.preview is not None and self.preview.running:
            self.preview.stop()
        self.preview_on = False
        self.state["preview"] = False
        self._led_mode("idle")
        # 2026-11-18: MPP 停流会连带关掉 DISP 管理器（attr/sys 变空、disp irq 消失），
        # UI 层随之黑屏。在后台线程里轮询：一旦显示真的被关掉就立刻 unblank，
        # 把"back 后黑几秒"压到最短；显示一直亮着则什么都不做（不触发重挂载）。
        try:
            import threading

            def _ensure_disp_on():
                import time as _t
                from ui.panelawake import PanelAwake
                _pa = PanelAwake()
                _end = _t.time() + 2.5
                while _t.time() < _end:
                    try:
                        with open("/sys/class/disp/disp/attr/sys") as _f:
                            _on = bool(_f.read().strip())
                    except (OSError, IOError):
                        _on = False
                    if not _on:
                        _pa.start()
                        return
                    _t.sleep(0.08)

            threading.Thread(target=_ensure_disp_on, daemon=True).start()
        except Exception:
            pass

    def preview_resume(self):
        # 2026-11-17: v4l2 也被 return 掉，导致相机页永远起不来；放行 v4l2
        # 2026-11-18: camera=off 启动时 mode=none，进相机页/按 ok 才按
        # /mnt/UDISK/preview_backend（缺省 mpp）起流，实现"平时不占 VIN"。
        if self.preview is None:
            return
        if self.preview.cfg.get("mode") not in ("mpp", "v4l2"):
            want = ""
            try:
                with open("/mnt/UDISK/preview_backend") as _f:
                    want = _f.read().strip()
            except (OSError, IOError):
                want = ""
            if want not in ("mpp", "v4l2"):
                want = "mpp"
            if not os.path.exists("/dev/video0"):
                return
            self.preview.cfg["mode"] = want
        self.preview_tries = 0                # 用户主动开预览：重试计数归零
        self.preview_retry_at = 0.0
        self.preview_gave_up = False          # 用户手动重试 = 重新开一轮
        self.preview_on = self.preview.start()
        self.state["preview"] = self.preview_on
        if self.preview_on:
            self.preview_warned = False
            self.preview_starts += 1
            self._led_mode("preview")
        else:
            self._led_mode("error")

    def enter_console(self):
        """切到屏上命令行（fbterm）：把 VIN 和 fb0 都让出去。

        退出码协议：`main.py` 看到 exit_reason=="console" 就 `return 42`，
        启动器 `/usr/bin/gui` 收到 42 起 fbterm；用户 exit 后再把 GUI 拉回来。
        所以这里**只需要**收尾 + 设退出原因，不用自己 exec 终端。
        录像中不给进（VIN 被占，命令行里也跑不了 MPP 样本）：先提示停录。
        """
        if self.state["recording"]:
            self.toast("录像中不能进命令行，请先停止录像", warning=True)
            return False
        self.preview_suspend()        # 停预览样本 -> 放掉 VIN，命令行里才能自己起样本
        self.exit_reason = "console"
        self.running = False
        print("进入命令行界面：停预览、让出 fb0（由启动器起 fbterm）")
        return True

    def shutdown(self):
        """退出前收尾：预览要停（否则下次起不来 VIN）、在放的音频要停（别变孤儿）。"""
        try:
            from . import fontft as _ft
            _ft.disk_flush_all()          # 字形磁盘缓存：退出前落盘
        except Exception:
            pass
        try:
            if self.rec.active:
                self.rec.stop()
            self.rec.close()
        except Exception:
            pass
        if self.preview is not None:
            try:
                self.preview.close()
            except Exception:
                pass
        self.preview_on = False
        try:
            from . import audio          # 循环 import 说明：audio 不 import app，安全
            audio.stop_all()
        except Exception:
            pass

    # ---------- 键分发 ----------
    def hints_for_current(self):
        if self.modal is not None:
            return {"ok": ("是", True), "back": ("否", True),
                    "left": ("选择", self.modal.focus > 0),
                    "right": ("选择", self.modal.focus < len(self.modal.buttons) - 1)}
        if self.menu is not None:
            return self.menu.hints()
        page = self.page()
        return page.hints() if page is not None else {}

    def handle(self, ev):
        # 2026-11-20 排障：按键处理里的异常要落 traceback（否则 GUI 直接退出、启动器拉回首页）
        try:
            return self._handle(ev)
        except Exception:
            try:
                import traceback
                log_err("handle(%r):\n" % (ev,) + traceback.format_exc())
            except Exception:
                pass
            raise

    def _handle(self, ev):
        # 2026-11-21: 方向键是否对调由**独立设置**控制（key_swap=1），
        # 不再跟屏幕旋转绑定 —— 用户可按自己"设备怎么摆"选择。
        try:
            cfg = getattr(self, "cfg", {}) or {}
            if str(cfg.get("key_swap", "0")) == "1" and ev.key in ("up", "down", "left", "right"):
                ev.key = {"up": "down", "down": "up", "left": "right", "right": "left"}[ev.key]
        except Exception:
            pass
        self.stats["events"] += 1
        self._log(ev)
        # 记录变化前的"栏位内容"，用于判断是否需要重画状态栏/提示栏
        hb = HintBar.cache_key(self.hints_for_current())
        sb = StatusBar(self.state).cache_key()
        if self.modal is not None:
            # ★长按会抑制 click 事件（keys.py 状态机）：弹窗里必须同时认 long，
            # 否则用户按 ok 稍久一点就"选了没反应"。
            if ev.action in ("click", "long") and ev.key == "ok":
                self.close_modal(self.modal.buttons[self.modal.focus] == "是")
            elif ev.action in ("click", "long") and ev.key == "back":
                self.close_modal(False)
            elif ev.action in ("press", "repeat") and ev.key in ("left", "right"):
                before = self.modal.focus
                self.modal.move(-1 if ev.key == "left" else 1)
                if self.modal is not None and self.modal.focus != before:
                    # 只重绘弹窗本身，不再整页重画 + dim（实测整页 ~600ms，这样 ~5ms）
                    self.damage = [self.modal.rect()]
            return
        if self.menu is not None:
            if self.menu.key(ev):
                self._after_key(hb, sb)
                return
            if self.menu is None:      # 菜单自己关掉了，本事件不再下发
                self.damage = None
                return
        page = self.page()
        if page is not None:
            page.key(ev)
        self._after_key(hb, sb)

    def _after_key(self, hints_before, status_before):
        """按键处理完：判断栏位是否需要更新；若页面没给脏矩形则整帧重绘。"""
        if self.damage is None:
            return
        if HintBar.cache_key(self.hints_for_current()) != hints_before:
            self.bars_dirty = True
        if StatusBar(self.state).cache_key() != status_before:
            self.bars_dirty = True

    def _log(self, ev):
        """按键日志（--log）：远程排查"哪个物理键对应哪个键名"很有用。"""
        if not self.log_path:
            return
        page = self.page()
        try:
            with open(self.log_path, "a") as f:
                f.write("%.3f  %-5s %-8s page=%s\n"
                        % (ev.t, ev.key, ev.action, page.title if page else "-"))
        except (OSError, IOError):
            pass

    def _log_frame(self, kind, rects):
        """逐帧日志（--trace）：看这一帧是整帧还是局部、刷了哪几块。"""
        if not (self.log_path and self.trace):
            return
        page = self.page()
        n = len(rects) if rects else 0
        try:
            with open(self.log_path, "a") as f:
                f.write("frame=%-4d %-8s rects=%-2d page=%s %s\n"
                        % (self.stats["frames"], kind, n,
                           page.title if page else "-", rects if rects else ""))
        except (OSError, IOError):
            pass

    # ---------- 周期 ----------
    def _draw_error(self, exc):
        """画一行错误提示（页面 draw 抛异常时兜底，让用户看到"出事了"而不是黑屏）。"""
        try:
            from . import draw as D
            from . import colors as C
            from .widgets import W, H
            y = H - 60
            self.scr.rect(0, y - 4, W - 1, y + 20, C.WARN_BG if hasattr(C, "WARN_BG") else C.PANEL)
            D.text(self.scr, 8, y, 16, "显示异常: %s" % str(exc)[:34], C.WARN, None)
        except Exception:
            pass

    def _tick_backends(self, now):
        """周期驱动预览后端：看门狗重试、状态回填、异常提示。

        注意：state["recording"] 由相机页管理，这里不能清（旧代码遗留的
        "录像已下线"会每秒把录像状态抹掉，导致预览重试看门狗把正在录像的
        sample 当成残留进程杀掉，表现就是"点录像后预览已停"）。
        """

        # 内存水位保护：可用内存太低时主动停预览。
        # 为什么：53MB 的板上内核 OOM 会杀进程，被杀的样本可能留 D 状态占死 VIN
        # （"越试越糟、只有断电能救"就是这么来的）。宁可暂时没画面。
        if (self.preview_on and not self.state.get("recording")
                and (now - getattr(self, "_mem_t", 0.0)) > 5.0):
            self._mem_t = now
            free = _mem_available_kb()
            if free is not None and free < MEM_FLOOR_KB:
                self.preview_suspend()
                self.state["warn"] = True
                self._log_note("内存不足（可用 %d kB < %d kB）：主动停预览"
                               % (free, MEM_FLOOR_KB))
                self.toast("内存不足，已停预览（回相机页按 ok 重开）", warning=True)

        # 2026-11-19: 预览状态轮询降到 ~300ms（原来每 100ms 读一次 /proc/日志，
        # 单核 A7 上没必要）；只看"进程是否活着/是否出帧"，300ms 足够。
        if self.preview is not None and (now - getattr(self, "_poll_t", 0.0)) >= 0.3:
            self._poll_t = now
            alive = self.preview.poll()
            if self.preview_on and not alive:
                self.preview_on = False
                self.state["preview"] = False
                self.preview_tries += 1
                need_reset = bool(self.preview.cfg.get("reset_vin"))
                # 起流有概率不出帧（见 ui/mpputil.py 顶部说明）：隔几秒自动重试
                if (not self.state["recording"]
                        and self.preview_tries <= int(self.preview.cfg["retry"])):
                    # 2026-11-19: 重试退避，避免摄像头缺失时固定 6s 一直刷
                    _base = float(self.preview.cfg["retry_gap_s"])
                    gap = min(_base * (2 ** max(0, self.preview_tries - 1)), 30.0)
                    self.preview_retry_at = now + gap
                    self._log_note("预览没了（%s）：第 %d 次重试，%.0f 秒后%s"
                                   % (self.preview.msg, self.preview_tries, gap,
                                      "（先复位 VIN）" if need_reset else ""))
                    self.toast("预览没起来，%.0f 秒后重试（第 %d 次）"
                               % (gap, self.preview_tries))
                elif not self.preview_warned and not self.state["recording"]:
                    self.preview_warned = True
                    self.preview_gave_up = True
                    self.preview_last_error = self.preview.msg
                    self.state["warn"] = True
                    self._log_note("预览重试上限(=%s)用完，放弃：%s"
                                   % (self.preview.cfg["retry"], self.preview.msg))
                    self.toast("预览中断：%s" % self.preview.msg, warning=True)
            elif (self.preview_reset is not None and self.preview_reset.done):
                # 复位做完：再拉一次预览
                ok = self.preview_reset.ok
                self.preview_reset = None
                if ok:
                    self.preview_on = self.preview.start()
                    self.state["preview"] = self.preview_on
                    self.state["warn"] = True
                    self._log_note("VIN 复位完成，重起预览 -> %s"
                                   % ("OK" if self.preview_on else self.preview.msg))
                    if not self.preview_on:
                        self.toast("复位后仍起不来：%s" % self.preview.msg,
                                   warning=True)
                else:
                    self.preview_warned = True
                    self.state["warn"] = True
                    self._log_note("VIN 复位失败，放弃（可能要断电重启）")
                    self.toast("相机没恢复（VIN 复位失败，可能要断电重启）",
                               warning=True)
            elif (self.preview_retry_at and not self.state["recording"]
                  and now >= self.preview_retry_at):
                self.preview_retry_at = 0.0
                if self.preview.cfg["reset_vin"]:
                    # VIN 楔住了：先后台复位（几十秒），别干等着再起一次
                    self.preview_reset = mpputil.VinReset(
                        log=self._log_note,
                        wait_s=float(self.preview.cfg["reset_wait_s"]),
                        clean_grace_s=float(self.preview.cfg["clean_grace_s"]))
                    self.preview_reset.start()
                    self._log_note("到点：后台开始复位 VIN（等 %.0f 秒）"
                                   % self.preview.cfg["reset_wait_s"])
                    self.toast("相机卡住，正在复位 VIN（约 %.0f 秒）…"
                               % self.preview.cfg["reset_wait_s"])
                else:
                    self.preview_on = self.preview.start()
                    self.state["preview"] = self.preview_on
                    self.state["warn"] = True
                    self._log_note("重试起预览 -> %s"
                                   % ("OK" if self.preview_on else self.preview.msg))

    def _log_note(self, text):
        """后端状态/复位线程的日志：既打印到 stdout，也追加到 --log 文件。

        板上排查"起流失败"全靠这些行（后台线程不能 print 到屏幕，先前的日志里
        看不到状态迁移，只能靠猜）。
        """
        try:
            print("[backend] %s" % text)
        except Exception:
            pass
        if not self.log_path:
            return
        try:
            with open(self.log_path, "a") as f:
                f.write("[backend] " + text + "\n")
        except (OSError, IOError):
            pass

    def _mem_guard(self):
        """内存看门狗：MemAvailable 偏低时主动释放可重建缓存（64MB 板 OOM 很致命）。"""
        try:
            avail = 0
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        avail = int(line.split()[1])
                        break
        except (OSError, IOError, ValueError, IndexError):
            return
        self._mem_avail = avail
        if avail >= 6000:
            return
        try:
            from . import draw as _d
            _d.clear_caches()
        except Exception:
            pass
        try:
            from . import widgets as _w
            _w._BAR_CACHE.clear()
        except Exception:
            pass
        page = self.page()
        trim = getattr(page, "trim_memory", None)
        if trim is not None:
            try:
                trim()
            except Exception:
                pass
        try:
            self._log_note("内存偏低：MemAvailable=%dKB，已释放字形/页面缓存" % avail)
        except Exception:
            pass
        self.damage = None

    def tick(self, now):
        # 字形磁盘缓存：每 60s 把新烤好的字形写盘（断电最多丢最近 1 分钟）
        if now - getattr(self, "_glyph_t", 0.0) > 60.0:
            self._glyph_t = now
            try:
                from . import fontft as _ft
                _ft.disk_flush_all()
            except Exception:
                pass
        # 空闲时后台预生成相册缩略图（只在家/系统/设置/音乐/小说/网络页且完全空闲时，
        # 每 20s 一批 6 张；第一次进相册就不用等"生成中…"）
        if (now - getattr(self, "_thumbpf_t", 0.0) > 20.0
                and not self.preview_on and not self.state.get("recording")
                and not self.screen_taken and self.menu is None and self.modal is None
                and not self.toasts):
            pg = self.page()
            _title = getattr(pg, "title", "") if pg is not None else ""
            if _title in ("主页", "系统", "设置", "音乐", "小说", "网络"):
                self._thumbpf_t = now
                try:
                    from . import thumbprefetch
                    thumbprefetch.kick(self, limit=6)
                except Exception:
                    pass
        # 内存看门狗：每 10s 检查一次（OOM 之前先自救）
        if now - getattr(self, "_mem_t", 0.0) > 10.0:
            self._mem_t = now
            self._mem_guard()
        # 全局：音乐自然播完 -> 自动连播（离开音乐页也能续播）
        try:
            from . import audio as _audio
            if _audio.PLAYER.poll_auto() == "auto-next":
                self.damage = None
        except Exception:
            pass
        self.blink = int(now * 2)          # 0.5s 一次闪烁
        self.state["blink"] = self.blink
        self._tick_backends(now)
        if self.state["recording"] and self.rec_start is not None:
            el = int(now - self.rec_start)
            self.state["elapsed"] = "%02d:%02d:%02d" % (
                el // 3600, (el % 3600) // 60, el % 60)
            left = max(0, 3600 - el)
            self.state["remaining"] = "剩余 %02d:%02d" % (left // 60, left % 60)
        self.toasts = [t for t in self.toasts if not t.expired(now)]
        page = self.page()
        if page is not None:
            page.tick(now)

    # ---------- 绘制 ----------
    def _draw_bars(self, scr):
        """状态栏 + 提示栏（带位图缓存，内容不变时只是拷贝行）。"""
        HintBar().blit(scr, self.hints_for_current())
        StatusBar(self.state).blit(scr)

    def draw(self):
        t0 = time.time()
        scr = self.scr
        # 局部刷新：只要能确定只改了少数区域，就只画那几块（板上整帧约 150ms，
        # 局部约 30-50ms）。菜单/弹窗/Toast 出现时一律整帧重绘。
        if self.damage is not None and self.menu is None \
                and not self.toasts and self.page() is not None:
            self._draw_damage()
            self.stats["draw_ms"] = (time.time() - t0) * 1000.0
            self.stats["frames"] += 1
            self.stats["partial"] = self.stats.get("partial", 0) + 1
            self._log_frame("partial", self.stats.get("last_blits"))
            return
        # 2026-11-19: 相机页有"预览洞"时不整屏 fill，只填洞外四块 ——
        # 否则每帧 fill 会把洞盖成不透明，页面每帧都得重写整个矩形（≈1MB）。
        t_fill = time.time()
        page = self.page()
        hole = None
        if self.modal is not None and self._modal_overlay_pending:
            # 弹窗刚打开：屏幕 buf 里已经是一帧完整页面，只需叠 dim + 弹窗，
            # 不再 fill/page.draw（板上整页约 600ms，这是"确认框卡"的最大头）。
            self._modal_overlay_pending = False
            page = None
        if page is not None and hasattr(page, "hole_rect"):
            try:
                hole = page.hole_rect()
            except Exception:
                hole = None
        if page is None:
            pass
        elif hole:
            hx, hy, hw, hh = hole
            if hy > 0:
                scr.rect(0, 0, scr.w - 1, hy - 1, C.BG)
            if hy + hh < scr.h:
                scr.rect(0, hy + hh, scr.w - 1, scr.h - 1, C.BG)
            if hx > 0:
                scr.rect(0, hy, hx - 1, hy + hh - 1, C.BG)
            if hx + hw < scr.w:
                scr.rect(hx + hw, hy, scr.w - 1, hy + hh - 1, C.BG)
        else:
            scr.fill(C.BG)
        if page is not None:
            page.draw(scr)
        t_page = time.time()
        if self.menu is not None:
            scr.dim((0, CONTENT_Y0, W - 1, CONTENT_Y1), 1)      # 内容区变暗
            self.menu.draw(scr)
        self._draw_bars(scr)
        for t in self.toasts:
            t.draw(scr)
        if self.modal is not None:
            scr.dim((0, CONTENT_Y0, W - 1, CONTENT_Y1), 1)
            self.modal.draw(scr)
        t_end = time.time()
        self.stats["frames"] += 1
        self.stats["draw_ms"] = (t_end - t0) * 1000.0
        self.stats["profile"] = {
            "fill_ms": (t_fill - t0) * 1000.0,
            "page_ms": (t_page - t_fill) * 1000.0,
            "bars_ms": (t_end - t_page) * 1000.0,
        }
        self.damage = None
        self.bars_dirty = False
        self._log_frame("full", None)

    def _draw_damage(self):
        """只重画脏矩形 + （必要时）状态栏/提示栏，并只把这些区域刷到屏幕。"""
        scr = self.scr
        page = self.page()
        d = self.damage
        if isinstance(d, tuple):        # 容错：允许页面给单个矩形
            d = [d]
        rects = list(d or [])
        self.damage = None
        modal_rect = self.modal.rect() if self.modal is not None else None
        for r in rects:
            inside_modal = False
            if modal_rect is not None:
                mx0, my0, mx1, my1 = modal_rect
                inside_modal = (r[0] >= mx0 and r[1] >= my0 and r[2] <= mx1 and r[3] <= my1)
            if not inside_modal:
                page.redraw(scr, r)
        if self.modal is not None:
            self.modal.draw(scr)      # 弹窗板式不透明，局部刷新时只需重画它
        blit_rects = list(rects)
        if self.bars_dirty:
            self.bars_dirty = False
            self._draw_bars(scr)
            blit_rects.append((0, 0, W - 1, STATUS_H - 1))
            blit_rects.append((0, HINT_Y0, W - 1, H - 1))
        for r in blit_rects:
            scr.blit(r)
        self._blitted = True
        self.stats["last_rects"] = len(blit_rects)
        self.stats["last_blits"] = blit_rects

    def is_dynamic(self):
        """当前是否有需要按周期重绘的内容（录像计时/闪烁/Toast/后端启动中）。"""
        if self.toasts or self.state["recording"]:
            return True
        if self.rec.state in ("starting", "stopping", "waiting", "resetting"):
            return True
        if self.preview_reset is not None or self.preview_retry_at:
            return True
        page = self.page()
        return bool(getattr(page, "animated", False))

    def quit_requested(self):
        """键盘后端（q / ESC）请求退出 UI。"""
        pads = getattr(self.keys, "pads", [self.keys])
        for p in pads:
            if getattr(p, "quit_requested", False):
                return True
        return getattr(self.keys, "quit_requested", False)

    def flush(self):
        if self._blitted:              # 局部刷新时已经就地把脏区刷到屏幕了
            self._blitted = False
            return
        t0 = time.time()
        self.scr.blit()
        self.stats["blit_ms"] = (time.time() - t0) * 1000.0

    def snapshot(self, path, blit=False):
        """渲染一帧并存成 PPM（host 侧转 PNG 看效果）。

        blit 默认 False：只存文件、不写屏；在 host 上误开真 fb0 也不会污染桌面。
        """
        self.damage = None             # 截图/自检一律整帧渲染
        self.draw()
        if blit:
            self._blitted = False
            self.flush()
        self.scr.save_ppm(path)

    # ---------- 主循环 ----------
    def loop(self, poll_ms=100, idle_redraw=0.5, max_frames=None, settle_s=1.2):
        """只在"有事件"或"页面是动态的"（录像计时/闪烁/Toast）时才重绘。

        静态页面（如设置）空闲时完全不占 CPU —— 板上整帧绘制约 100-150ms，
        不能无脑定时重绘。

        settle_s：启动后的"稳定期"（默认 3 秒）内按 idle_redraw 周期整帧重绘。
        板子上实测：屏上原有程序（如 fbterm）退出时会把自己保存的旧画面回写，
        可能晚于我们第一帧，所以启动阶段多刷几次整帧兜底。
        """
        last_draw = 0.0
        frames = 0
        t_start = time.time()
        settle_until = t_start + max(0.0, settle_s)
        while self.running:
            need = False
            for ev in self.keys.poll(poll_ms):
                self.handle(ev)
                need = True
            if self.quit_requested():
                print("收到退出请求（q / ESC），退出 UI")
                break
            now = time.time()
            try:
                self.tick(now)
            except Exception:
                try:
                    import traceback
                    log_err("tick:\n" + traceback.format_exc())
                except Exception:
                    pass
            if self.screen_taken:
                # 2026-11-27：相册等"外部程序接管屏幕"模式：UI 完全不画/不刷，
                # 否则会把 imgview 画好的图片覆盖掉（退回到上一步时由页面清掉该标志）。
                last_draw = now
                continue
            in_settle = now < settle_until
            if need or in_settle or (self.is_dynamic() and (now - last_draw) >= idle_redraw):
                if in_settle:
                    self.damage = None      # 稳定期内一律整帧重绘
                try:
                    self.draw()
                    self.flush()
                except Exception as e:
                    # 页面里的任何异常都不能让界面整体死掉：记日志 + 画一行提示，继续跑
                    self._log_note("绘制异常（已兜住，界面继续）：%r" % e)
                    try:
                        import traceback
                        log_err(traceback.format_exc())
                    except Exception:
                        pass
                    try:
                        self.damage = None
                        self._draw_error(e)
                        self.flush()
                    except Exception:
                        pass
                last_draw = now
                frames += 1
                if self.stats.get("verbose") and (frames <= 3 or frames % 20 == 0):
                    p = self.stats.get("profile", {})
                    print("[profile] frame=%d draw=%.1fms (fill=%.1f page=%.1f bars=%.1f) blit=%.1fms"
                          % (frames, self.stats["draw_ms"], p.get("fill_ms", 0),
                             p.get("page_ms", 0), p.get("bars_ms", 0),
                             self.stats.get("blit_ms", 0)))
                if max_frames and frames >= max_frames:
                    break
        self.shutdown()                   # 收尾：停录像、停预览（别占着 VIN）
        self.keys.close()
        return self.exit_reason

    # ---------- 脚本驱动（--seq：自动回放按键，便于截图/自测） ----------
    def run_script(self, tokens):
        """tokens 形如 ['down', 'down', 'long:ok']；返回事件字符串列表。"""
        out = []
        for tok in tokens:
            if not tok:
                continue
            self.keys.inject(tok)
            for ev in self.keys.poll(1):
                self.handle(ev)
                out.append(str(ev))
            self.tick(time.time())
        return out
