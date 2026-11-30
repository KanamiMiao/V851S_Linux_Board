# -*- coding: utf-8 -*-
"""输入层：6 键 -> 事件。

事件模型（动作）：
  press    按下瞬间
  release  抬起瞬间
  click    短按（抬起时未达长按阈值）—— 页面上的"确定/返回"用这个
  long     按住达到 long_ms（800ms）时立即发出
  repeat   长按持续中，每 repeat_ms（180ms）发一次 —— 用于方向键连发

后端：
  GpioKeypad   真机：/sys/class/gpio + poll()（中断语义，无需重编内核）
  SimKeypad    模拟：从 stdin 读按键名（SSH 里也能驱动真机 UI），或程序注入
  MultiKeypad  合并多个后端（真按键 + 调试注入 同时可用）

默认引脚（D1，待实测确认）：back=PA6 ok=PA7 right=PA8 left=PA9 down=PA10 up=PA11
"""
import glob
import os
import select
import struct
import sys
import time

KEYS = ("back", "ok", "up", "down", "left", "right")

# PA6..PA11 -> 全局 gpio 号
DEFAULT_PINS = {"back": 6, "ok": 7, "right": 8, "left": 9, "down": 10, "up": 11}

LONG_MS = 450
REPEAT_MS = 180
DEBOUNCE_MS = 20


class Event(object):
    __slots__ = ("key", "action", "t")

    def __init__(self, key, action, t):
        self.key = key
        self.action = action
        self.t = t

    def __repr__(self):
        return "%s:%s" % (self.key, self.action)


class Keypad(object):
    """按键状态机基类：后端只需调用 _press()/_release()，由这里产生长短按/连发。"""

    def __init__(self, long_ms=LONG_MS, repeat_ms=REPEAT_MS, debounce_ms=DEBOUNCE_MS):
        self.long_ms = long_ms
        self.repeat_ms = repeat_ms
        self.debounce_ms = debounce_ms
        self.state = {}
        for k in KEYS:
            self.state[k] = {"pressed": False, "ignore": False, "long": False,
                             "t_press": 0.0, "t_next_rep": 0.0, "t_edge": 0.0}
        self.queue = []
        self.pending_rel = []      # [(key, t)] 用于 hold:key:secs 注入
        self._inj_t = 0.0          # 注入用的模拟时钟（避免连续注入被去抖吞掉）

    # ---------- 内部：状态机 ----------
    def _now(self):
        return time.time()

    def _press(self, key, t=None):
        st = self.state[key]
        t = self._now() if t is None else t
        if st["pressed"] or (t - st["t_edge"]) * 1000.0 < self.debounce_ms:
            return
        st["pressed"] = True
        st["long"] = False
        st["t_press"] = t
        st["t_edge"] = t
        st["t_next_rep"] = t + self.long_ms / 1000.0
        self.queue.append(Event(key, "press", t))

    def _release(self, key, t=None):
        st = self.state[key]
        t = self._now() if t is None else t
        if not st["pressed"]:
            return
        st["pressed"] = False
        st["t_edge"] = t
        if not st["ignore"] and not st["long"]:
            self.queue.append(Event(key, "click", t))
        st["ignore"] = False
        self.queue.append(Event(key, "release", t))

    def _timers(self, t):
        for k in KEYS:
            st = self.state[k]
            if not st["pressed"] or st["ignore"]:
                continue
            elapsed_ms = (t - st["t_press"]) * 1000.0
            # 注意：浮点下 (t+0.8)-t 可能只有 799.99…，所以留 1ms 容差
            if not st["long"] and elapsed_ms >= self.long_ms - 1.0:
                st["long"] = True
                st["t_next_rep"] = t + self.repeat_ms / 1000.0
                self.queue.append(Event(k, "long", t))
            elif st["long"] and t >= st["t_next_rep"] - 1e-6:
                st["t_next_rep"] = t + self.repeat_ms / 1000.0
                self.queue.append(Event(k, "repeat", t))
        if self.pending_rel:
            due = [it for it in self.pending_rel if it[1] <= t]
            self.pending_rel = [it for it in self.pending_rel if it[1] > t]
            for key, _tt in due:
                self._release(key, t)

    def _drain(self):
        q = self.queue
        self.queue = []
        return q

    # ---------- 注入（脚本/测试驱动） ----------
    ACTIONS = ("press", "release", "click", "long", "longtap", "repeat", "hold")

    def inject(self, token, t=None):
        """兼容两种写法：
             动作在前:  long:ok  press:ok  hold:ok:1.2  click:down
             按键在前:  ok       down:long  back:press
           裸按键名 = 短按(click)。
        """
        parts = [p for p in token.strip().split(":") if p != ""]
        if not parts:
            return
        extra = parts[2] if len(parts) > 2 else None
        if parts[0] in self.ACTIONS:
            act = parts[0]
            key = parts[1] if len(parts) > 1 else None
        else:
            key = parts[0]
            act = parts[1] if len(parts) > 1 else "click"
        if key not in self.state:
            print("keys: 未知按键 '%s'（可用: %s）" % (key, "/".join(KEYS)))
            return
        if t is None:
            # 模拟时钟：每个注入至少间隔 120ms，且必须晚于所有按键的最后一次边沿，
            # 否则会被 20ms 去抖吞掉（longtap/hold 注入会把时间戳推到未来）
            latest_edge = 0.0
            for st in self.state.values():
                if st["t_edge"] > latest_edge:
                    latest_edge = st["t_edge"]
            self._inj_t = max(self._now(), self._inj_t + 0.12, latest_edge + 0.05)
            t = self._inj_t
        if act == "press":
            self._press(key, t)
        elif act == "release":
            self._release(key, t)
        elif act == "click":
            self._press(key, t)
            self._release(key, t + 0.03)
        elif act == "long":
            self._press(key, t)
            self._timers(t + self.long_ms / 1000.0)
        elif act == "longtap":          # 按下 -> 达到长按 -> 抬开（键盘模拟长按用）
            self._press(key, t)
            tl = t + self.long_ms / 1000.0
            self._timers(tl)
            self._release(key, tl + 0.03)
        elif act == "repeat":
            self._press(key, t)
            tt = t + self.long_ms / 1000.0
            self._timers(tt)
            self._timers(tt + self.repeat_ms / 1000.0)
        elif act == "hold":
            secs = float(extra) if extra else 1.0
            self._press(key, t)
            self.pending_rel.append((key, t + secs))
        else:
            print("keys: 未知动作 '%s'（可用: %s）" % (act, "/".join(self.ACTIONS)))

    def poll(self, timeout_ms=200):
        """无后端时的基类实现：只跑定时器（长按/连发）并返回已排队的事件。

        这样 `--keys none` + `--seq` 的脚本驱动也能工作。
        """
        self._timers(self._now())
        if not self.queue and not self.pending_rel:
            time.sleep(min(timeout_ms / 1000.0, 0.05))
        return self._drain()

    def close(self):
        pass

class GpioKeypad(Keypad):
    """真机后端：sysfs GPIO + poll()（边沿中断）。外部上拉 -> 按下=0，抬起=1。"""

    def __init__(self, pins=None, gpio_root="/sys/class/gpio", active_low=True, **kw):
        Keypad.__init__(self, **kw)
        self.pins = dict(pins or DEFAULT_PINS)
        self.root = gpio_root
        self.active_low = active_low
        # ★2026-11-04：默认**不再设 edge**（原因见 setup() 里的长注释）。
        #   需要回退旧行为：环境变量 KEYS_USE_EDGE=1
        self.use_edge = bool(int(os.environ.get("KEYS_USE_EDGE", "0") or 0))
        self.fds = {}            # 能设 edge 的引脚：value fd（poll(POLLPRI) 拿边沿）
        self.level_fds = {}      # 设不上 edge 的引脚：退回"定期采样电平"（2026-09-24 2.0 板实测）
        self.level_last = {}
        self.errors = []

    def _w(self, path, value):
        with open(path, "w") as f:
            f.write(str(value))

    def setup(self):
        for key, pin in sorted(self.pins.items(), key=lambda kv: kv[1]):
            d = os.path.join(self.root, "gpio%d" % pin)
            try:
                if not os.path.isdir(d):
                    self._w(os.path.join(self.root, "export"), pin)
                    for _ in range(20):
                        if os.path.isdir(d):
                            break
                        time.sleep(0.01)
                    else:
                        raise OSError("export gpio%d 超时" % pin)
                self._w(os.path.join(d, "direction"), "in")
                edge_ok = False
                # ★★2026-11-04 重要：**默认不写 edge**★★
                #   2.0 板（新板）把原来 mipib 的 6 个脚（PA6–PA11）改成了按键输入，
                #   而 PA6–PA11 在 SoC 上**紧邻 mipia 的 6 根 MIPI 差分线（PA0–PA5）**。
                #   写 edge 会让内核在这 6 个脚上挂 GPIO 边沿中断（/proc/interrupts 里
                #   `sunxi_pio_edge 6..11 Edge`），而本板实测：
                #     · edge 写成功但事件根本不来（2026-09-24 已记录）；
                #     · 摄像头一起流（PA0–PA5 几百 MHz 翻转）→ 紧邻脚被耦合 → 系统在出帧后
                #       0.5~1 秒内崩（内存被踩，崩点随机：块层 / mm / 打印路径）。
                #   实测关掉这 6 个边沿中断后，同一套起流流程**不再整机死**（内核存活）。
                #   按键功能不受影响：下面"电平轮询"才是本板真正的按键来源 ✓。
                if self.use_edge:
                    for e in ("both", "falling", "rising"):
                        try:
                            self._w(os.path.join(d, "edge"), e)
                            edge_ok = True
                            break
                        except (OSError, IOError):
                            continue
                if not edge_ok:
                    self.errors.append("gpio%d(%s): 未用 edge，走电平轮询（功能正常）" % (pin, key))
                fd = os.open(os.path.join(d, "value"), os.O_RDONLY | os.O_NONBLOCK)
                if edge_ok:
                    self.fds[key] = fd
                # ★2026-09-24 2.0 板实测：`edge` **写得进去但事件不来** ✗（"写成功"是假象 ✗）→
                #   所以**所有引脚都额外进"电平轮询"**，它才是本板上按键的实际来源 ✓；
                #   有 edge 的引脚也留着这条 fd（两条路的事件由同一状态机去重 ✓ 不会重复触发 ✓）。
                self.level_fds[key] = fd
                self.level_last[key] = self._read(fd)
            except (OSError, IOError) as e:
                self.errors.append("gpio%d(%s): %s" % (pin, key, e))
        # 基线同步：忽略"启动时就已经按住"的那一次，避免误触发一次 click
        for key, fd in list(self.fds.items()) + list(self.level_fds.items()):
            v = self._read(fd)
            if v is not None and v == (0 if self.active_low else 1):
                st = self.state[key]
                st["ignore"] = True
                st["pressed"] = True
                st["t_press"] = self._now()
        return self

    def _read(self, fd):
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            data = os.read(fd, 8)
            if not data:
                return None
            return int(data.decode().strip())
        except (OSError, IOError, ValueError):
            return None

    def _sample_levels(self):
        """没有 edge 的引脚：定期读电平，变化就当边沿（按下/抬起）—— 见 setup() 里的说明。"""
        for key, fd in self.level_fds.items():
            v = self._read(fd)
            if v is None or v == self.level_last.get(key):
                continue
            self.level_last[key] = v
            if v == (0 if self.active_low else 1):
                self._press(key)
            else:
                self._release(key)

    def poll(self, timeout_ms=200):
        self._timers(self._now())
        rev = {}
        poller = select.poll()
        for key, fd in self.fds.items():
            poller.register(fd, select.POLLPRI | select.POLLERR)
            rev[fd] = key
        if self.level_fds:
            timeout_ms = min(timeout_ms, 30)   # 有电平轮询的引脚：采样周期上限 30ms
        if not self.fds and not self.level_fds:
            time.sleep(timeout_ms / 1000.0)
            return self._drain()
        if self.fds:
            for fd, _flags in poller.poll(timeout_ms):
                key = rev.get(fd)
                if key is None:
                    continue
                v = self._read(fd)
                if v is None:
                    continue
                if v == (0 if self.active_low else 1):
                    self._press(key)
                else:
                    self._release(key)
        else:
            time.sleep(timeout_ms / 1000.0)
        self._sample_levels()
        self._timers(self._now())
        return self._drain()

    def close(self):
        seen = set()
        for fd in list(self.fds.values()) + list(self.level_fds.values()):
            if fd in seen:            # 同一个脚可能在两条路里都登记了 ✓ 别关两次
                continue
            seen.add(fd)
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds = {}
        self.level_fds = {}

class SimKeypad(Keypad):
    """模拟后端：从 stdin 逐行读按键（SSH 里敲 'down'、'long:ok'）。"""

    def __init__(self, stream=None, **kw):
        Keypad.__init__(self, **kw)
        self.stream = stream or sys.stdin

    def poll(self, timeout_ms=200):
        deadline = self._now() + timeout_ms / 1000.0
        while True:
            now = self._now()
            self._timers(now)
            left = deadline - now
            if left <= 0:
                break
            try:
                r, _, _ = select.select([self.stream], [], [], min(left, 0.05))
            except (OSError, ValueError):
                break
            if r:
                line = self.stream.readline()
                if not line:
                    time.sleep(0.05)
                    continue
                line = line.strip()
                if line:
                    self.inject(line)
        return self._drain()


class TtyKeypad(Keypad):
    """PC 键盘后端：把方向键/回车/退格当 6 键用（在 SSH 里驱动真机 UI）。

        ↑ ↓ ← →      ->  up / down / left / right
        回车 Enter    ->  ok
        退格 Backsp   ->  back
        额外快捷键    ->  o=确定  b=返回  l=长按确定  L=长按返回  q=退出 UI

    说明：终端不会给"抬起"事件，所以每次按键合成 press + 30ms 后 release，
    短按(click)由 release 产生；按住方向键时终端会连续发序列，正好当连发用。
    需要 stdin 是 tty（SSH 会话里就是）；不是 tty 时自动退化为按行读取。
    """

    SEQ = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left",
           b"\x1bOA": "up", b"\x1bOB": "down", b"\x1bOC": "right", b"\x1bOD": "left"}
    SIMPLE = {b"\r": "ok", b"\n": "ok", b"\x7f": "back", b"\x08": "back", b" ": "ok"}
    EXTRA = {b"o": "click:ok", b"b": "click:back",
             b"l": "longtap:ok", b"L": "longtap:back"}
    QUIT = (b"q",)

    def __init__(self, fd=0, **kw):
        Keypad.__init__(self, **kw)
        self.fd = fd
        self.buf = b""
        self.t_esc = 0.0
        self.quit_requested = False
        self.saved_term = None
        self.eof = False

    def setup(self):
        try:
            import termios
            import tty
        except ImportError:
            return self
        try:
            if not os.isatty(self.fd):
                return self
            self.saved_term = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)          # 关掉行缓冲/回显，但保留 Ctrl-C
        except (OSError, IOError, ValueError):
            self.saved_term = None
        return self

    def _tap(self, key):
        t = self._now()
        self._press(key, t)
        self._release(key, t + 0.03)

    def _parse(self):
        while self.buf:
            if self.buf[0:1] == b"\x1b":
                if len(self.buf) >= 3:
                    tok, self.buf = self.buf[:3], self.buf[3:]
                    key = self.SEQ.get(tok)
                    if key:
                        self._tap(key)
                    continue
                if not self.t_esc:
                    self.t_esc = self._now()
                    break                        # 可能是方向键前缀，等后续字节
                if self._now() - self.t_esc > 0.05:
                    self.buf = b""               # 孤立的 ESC：退出 UI
                    self.quit_requested = True
                break
            ch, self.buf = self.buf[:1], self.buf[1:]
            key = self.SIMPLE.get(ch)
            if key:
                self._tap(key)
            elif ch in self.EXTRA:
                self.inject(self.EXTRA[ch])      # 值是 str（如 "long:back"）
            elif ch in self.QUIT:
                self.quit_requested = True

    def poll(self, timeout_ms=200):
        deadline = self._now() + timeout_ms / 1000.0
        while True:
            now = self._now()
            self._timers(now)
            left = deadline - now
            if left <= 0:
                break
            if self.eof:                     # stdin 关了（管道结束）：别忙等
                time.sleep(min(left, 0.05))
                continue
            try:
                r, _, _ = select.select([self.fd], [], [], min(left, 0.05))
            except (OSError, ValueError):
                break
            if not r:
                continue
            try:
                data = os.read(self.fd, 64)
            except (OSError, IOError):
                break
            if not data:
                self.eof = True
                continue
            self.buf += data
            self._parse()
        return self._drain()

    def close(self):
        if self.saved_term is not None:
            try:
                import termios
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved_term)
            except (ImportError, OSError, IOError):
                pass
            self.saved_term = None


class EvdevKeypad(Keypad):
    """真机 **USB 键盘**后端：读内核 evdev 事件（/dev/input/eventN）。

    与 GpioKeypad 是两条完全独立的路：
      * 板上 6 个**物理按键** -> sysfs GPIO 电平（GpioKeypad）
      * 插在板上的 **USB 键盘**  -> 内核 HID -> evdev 事件文件（本类）

    为什么必须自己读：GUI 不是虚拟终端（VT），内核只会把键盘事件交给 VT/evdev 的
    消费者，**不会**送进我们的进程 —— 所以在 GUI 里按键盘，之前一点反应都没有。

    内核已具备 `CONFIG_INPUT_EVDEV=y` + `CONFIG_USB_HID=y`，无需改动内核。

    映射（2026-09-19 与用户确认，只要这 6 个）：
        ↑ ↓ ← →   -> up / down / left / right
        回车 Enter -> ok      （含小键盘回车）
        退格 Backsp -> back
    **按住不放 = 长按**：evdev 会给真实的"按下/抬起"事件，长按由基类按时间判定。
    热插拔：开机没插键盘也没关系，`poll()` 里每 2 秒重扫一次 /dev/input/event*。

    测试：`tools/test_keys_evdev.py` 用一个**假事件文件**喂事件（不需要硬件）。
    """

    EV_KEY = 1
    # 32 位内核里 struct input_event = timeval(2×long=8B) + u16 + u16 + s32 = 16B
    EV = struct.Struct("iiHHi")
    KEYMAP = {
        103: "up", 108: "down", 105: "left", 106: "right",
        28: "ok", 96: "ok",              # KEY_ENTER / KEY_KPENTER
        14: "back",                      # KEY_BACKSPACE
    }
    SCAN_INTERVAL = 2.0                  # 没设备时多久重扫一次（热插拔）

    def __init__(self, path=None, scan_interval=None, **kw):
        Keypad.__init__(self, **kw)
        self.path = path                 # 指定设备（None=自动发现）
        self.scan_interval = scan_interval or self.SCAN_INTERVAL
        self.fds = []                    # 打开的事件设备 fd
        self.fdname = {}                 # fd -> 设备路径（日志用）
        self._next_scan = 0.0
        self.quit_requested = False

    # ---------- 设备发现 ----------
    @staticmethod
    def _device_name(path):
        """读 /sys/class/input/eventN/device/name（读不到返回空串）。"""
        try:
            with open("/sys/class/input/%s/device/name" % os.path.basename(path)) as f:
                return f.read().strip()
        except (OSError, IOError):
            return ""

    def _discover(self, now=None):
        """扫描 /dev/input/event*，**增量**打开还没打开的设备；名字像键盘的优先。

        ★增量很重要：GUI 启动时会把当时存在的 event0/1/2 全打开，之后**新插的键盘**
        是新的 eventN —— 若只在整个 fds 为空时才扫描，就永远发现不了它
        （现象：键盘必须启动前插好，2026-09-19 用户实测反馈）。
        """
        now = self._now() if now is None else now
        self._next_scan = now + self.scan_interval
        # path 可以是具体设备，也可以是通配（如 /dev/input/event*），便于指定/测试
        cands = sorted(glob.glob(self.path)) if self.path else sorted(glob.glob("/dev/input/event*"))
        if not cands:
            return
        have = set(self.fdname.values())
        def rank(p):
            n = self._device_name(p).lower()
            return 0 if any(k in n for k in ("kbd", "keyboard", "hid", "usb")) else 1
        for p in sorted([c for c in cands if c not in have], key=rank):
            try:
                fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            self.fds.append(fd)
            self.fdname[fd] = p
            print("keys: evdev 打开 %s(%s)" % (p, self._device_name(p) or "?"))

    def setup(self):
        self._discover()
        if not self.fds:
            print("keys: evdev 暂无键盘设备（每 %.0fs 会重扫，插上即可用）"
                  % self.scan_interval)
        return self

    # ---------- 事件 ----------
    def poll(self, timeout_ms=200):
        now = self._now()
        if now >= self._next_scan:           # 定期重扫（含已打开设备时的增量发现）
            self._discover(now)
        if self.fds:
            try:
                ready, _, _ = select.select(self.fds, [], [], max(0.01, timeout_ms / 1000.0))
            except (OSError, IOError, ValueError):
                ready = []
            for fd in ready:
                try:
                    data = os.read(fd, self.EV.size * 64)
                except (OSError, IOError):
                    self._drop(fd)
                    continue
                if not data:
                    self._drop(fd)       # 设备被拔掉（EOF）
                    continue
                self._feed(data)
        self._timers(self._now())
        return self._drain()

    def _feed(self, data):
        sz = self.EV.size
        for off in range(0, len(data) - sz + 1, sz):
            _sec, _usec, etype, code, val = self.EV.unpack_from(data, off)
            if etype != self.EV_KEY:
                continue
            key = self.KEYMAP.get(code)
            if not key:
                continue
            t = self._now()
            if val == 1:
                self._press(key, t)
            elif val == 0:
                self._release(key, t)
            # val == 2 是内核连发：交给基类的 repeat 逻辑，不重复 press

    def _drop(self, fd):
        try:
            os.close(fd)
        except OSError:
            pass
        self.fds = [f for f in self.fds if f != fd]
        self.fdname.pop(fd, None)
        # 掉线了：等一个扫描周期再找（避免对着已消失的设备忙扫；插回来 2s 内也能用）
        self._next_scan = self._now() + self.scan_interval

    def close(self):
        for fd in list(self.fds):
            self._drop(fd)


class MultiKeypad(Keypad):
    """把多个后端的原始按键合并成一个事件流（共用同一状态机与队列）。"""

    def __init__(self, pads):
        Keypad.__init__(self)
        self.pads = list(pads)
        for p in self.pads:
            p.state = self.state
            p.queue = self.queue
            p.pending_rel = self.pending_rel
            p._now = self._now

    def poll(self, timeout_ms=200):
        out = []
        slice_ms = max(10, timeout_ms // max(1, len(self.pads)))
        for p in self.pads:
            try:
                out += p.poll(slice_ms)
            except (OSError, IOError) as e:
                print("keys: 后端 %s 出错: %s" % (p.__class__.__name__, e))
        self._timers(self._now())
        out += self._drain()
        return out

    def close(self):
        for p in self.pads:
            p.close()


def make_keypad(spec, pins=None, long_ms=LONG_MS, repeat_ms=REPEAT_MS,
                debounce_ms=DEBOUNCE_MS, stdin_stream=None, evdev_path=None):
    """按字符串创建后端：'gpio' / 'evdev' / 'tty' / 'stdin' / 'gpio,evdev' / 'none'

    gpio  = 板上 6 个物理按键（sysfs + poll）
    evdev = **插在板上的 USB 键盘**（读 /dev/input/eventN，见 EvdevKeypad）
    tty   = PC 键盘（方向键/回车/退格）—— SSH 里驱动真机 UI 用
    stdin = 在 SSH 里敲按键名（down / ok / long:back）
    """
    names = [s.strip() for s in (spec or "none").split(",") if s.strip()]
    pads = []
    for n in names:
        if n == "gpio":
            pads.append(GpioKeypad(pins=pins, long_ms=long_ms, repeat_ms=repeat_ms,
                                   debounce_ms=debounce_ms).setup())
        elif n == "evdev":
            pads.append(EvdevKeypad(path=evdev_path or None, long_ms=long_ms,
                                    repeat_ms=repeat_ms, debounce_ms=debounce_ms).setup())
        elif n == "tty":
            pads.append(TtyKeypad(long_ms=long_ms, repeat_ms=repeat_ms,
                                  debounce_ms=debounce_ms).setup())
        elif n == "stdin":
            pads.append(SimKeypad(stream=stdin_stream, long_ms=long_ms,
                                  repeat_ms=repeat_ms, debounce_ms=debounce_ms))
        elif n == "none":
            pass
        else:
            print("keys: 未知后端 '%s'（可用 gpio/evdev/tty/stdin/none）" % n)
    if not pads:
        return Keypad(long_ms=long_ms, repeat_ms=repeat_ms, debounce_ms=debounce_ms)
    if len(pads) == 1:
        return pads[0]
    return MultiKeypad(pads)
