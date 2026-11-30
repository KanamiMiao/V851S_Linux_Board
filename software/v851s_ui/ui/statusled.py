#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统运行指示灯（用户态心跳）—— 主程序里起一个后台线程闪灯。

硬件（2026-09-23 用户接线）：3.3V —(1k)— LED/二极管 — PD21
    → **低电平点亮（GPIO 灌电流）= active low**，写 0 亮、写 1 灭。
    （AI 建议的那种接法：LED 串电阻到 3.3V，脚做灌电流；对 GPIO 更友好，不必源出电流。）

为什么不用内核 leds-gpio + heartbeat 触发器：
    本板内核没编 LED class（CONFIG_NEW_LEDS / LEDS_GPIO / LEDS_TRIGGERS 全未设置，已确认）→
    要走那条路得重建内核；而且用户态还能表达"**UI 活着才闪**"这个更准的语义（内核挂了不闪、
    UI 崩了也不闪），正好对应用户要的"系统运行灯"。

⚠️ PD21 与以太网 MDIO 冲突（board.dts 的 gmac0_pins_a_mdio 用了 PD20/PD21，且 &gmac0 = okay）：
   一旦把 PD21 配成 GPIO 输出，MAC 的 MDIO 就被抢走 → 有线网挂。两种处理：
     · 保留有线网 → LED 换空闲 GPIO，然后用环境变量 STATUSLED_PIN=PXNN 覆盖；
     · 确定不用有线网 → board.dts 里 &gmac0 改 status = "disabled"。
   （引脚可换：`STATUSLED_PIN`；接线极性相反：`STATUSLED_ACTIVE_LOW=0`）
"""
import os
import threading
import time

BANKS = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5, "G": 6, "H": 7, "L": 8}


def pin_number(name):
    """PD21 -> 3*32+21 = 117；解析不了返回 None"""
    name = (name or "").strip().upper()
    if len(name) < 3 or name[0] != "P" or name[1] not in BANKS:
        return None
    try:
        return BANKS[name[1]] * 32 + int(name[2:])
    except ValueError:
        return None


class StatusLed(object):
    def __init__(self, pin=None, active_low=None, cycle=2.0, on_s=0.4):
        self._fds = {}
        self.pin = pin or os.environ.get("STATUSLED_PIN", "PD21")
        if active_low is None:
            active_low = os.environ.get("STATUSLED_ACTIVE_LOW", "1") != "0"
        self.active_low = bool(active_low)
        self.cycle = float(cycle)      # 一个心跳周期（秒）
        self.on_s = float(on_s)        # 单次点亮的时长
        self.sw_root = os.environ.get("STATUSLED_SW_ROOT", "/sys/class/gpio_sw")
        self.gpio_root = os.environ.get("STATUSLED_GPIO_ROOT", "/sys/class/gpio")
        self.kind = None               # sw | sys
        self.dir = None
        self.fail = 0                  # 写入失败次数（第一次失败会打印原因）
        self._thread = None
        self._run = False
        self._probe()

    # ---- 后端探测：Allwinner 的 gpio_sw 优先，退到内核标准 gpio 类 ----
    def _probe(self):
        d = os.path.join(self.sw_root, self.pin)
        if os.path.isdir(d) and os.access(d, os.W_OK):
            self.kind, self.dir = "sw", d
            return
        n = pin_number(self.pin)
        if n is None:
            return
        d = os.path.join(self.gpio_root, "gpio%d" % n)
        try:
            if not os.path.isdir(d):
                with open(os.path.join(self.gpio_root, "export"), "w") as fh:
                    fh.write("%d" % n)
                time.sleep(0.05)
        except (OSError, IOError):
            return
        if os.path.isdir(d) and os.access(d, os.W_OK):
            self.kind, self.dir = "sys", d

    def available(self):
        return self.kind is not None

    def _write(self, rel, val):
        # 2026-11-19: sysfs 句柄常开，心跳不再每次 open/write/close
        try:
            fd = self._fds.get(rel)
            if fd is None:
                # 2026-11-19: sysfs 不支持 seek，不能复用文件对象 seek(0)；
                # 用裸 fd + os.write（每次 write 都是一次完整 sysfs 写），心跳才闪得起来。
                fd = os.open(os.path.join(self.dir, rel), os.O_WRONLY)
                self._fds[rel] = fd
            os.write(fd, str(val).encode())
            self.fail = 0
            return True
        except (OSError, IOError) as e:
            self.fail += 1
            if self.fail == 1:      # 只报第一次，别刷屏
                # 2026-09-24 教训：灯不闪时写入是**静默失败**的（PD21 被以太网 MDIO 占着 ✗），
                # 谁都看不出来 → 这里必须说出来，并指向自检命令
                print("状态灯: 写 %s/%s 失败（%s）→ 引脚可能被别的功能占着"
                      "（如 PD21=以太网 MDIO）；排查：/usr/bin/statusled status" % (self.pin, rel, e))
            return False

    def set(self, on):
        """on=True 点亮（本板 = 写 0）"""
        if not self.available():
            return False
        lvl = 0 if (on == self.active_low) else 1   # active_low: 亮=0
        if self.kind == "sw":
            self._write("direction", "out")
            return self._write("data", lvl)
        self._write("direction", "out")
        return self._write("value", lvl)

    # ---- 心跳：**一眼能看见**的节奏（亮 0.4s / 灭 1.6s）----
    # 2026-09-24：原来是"每 2 秒闪两下、每下 90ms"，实测太短太暗（1k 限流后仅 ~1.5mA）✗，
    # 用户根本看不出灯在闪 ✗ → 改成单个 0.4 秒的长亮 + 1.6 秒灭 ✓（周期仍是 2 秒 ✓）。
    def _loop(self):
        # 2026-11-19: 语义化闪烁。模式由 /tmp/led_mode 决定（app 在预览起停时写）：
        #   idle    = 慢闪（亮0.4s/周期2s）
        #   preview = 快闪（亮0.12s/周期0.4s）
        #   error   = 双闪后停顿
        while self._run:
            mode = "idle"
            try:
                with open("/tmp/led_mode") as f:
                    m = f.read().strip()
                if m in ("idle", "preview", "error"):
                    mode = m
            except (OSError, IOError):
                pass
            if mode == "error":
                for _ in range(2):
                    self.set(True)
                    self._sleep(0.08)
                    self.set(False)
                    self._sleep(0.12)
                self._sleep(0.6)
                continue
            if mode == "preview":
                self.set(True)
                self._sleep(0.12)
                self.set(False)
                self._sleep(0.28)
                continue
            self.set(True)
            self._sleep(self.on_s)
            self.set(False)
            self._sleep(max(0.1, self.cycle - self.on_s))

    def _sleep(self, s):
        """分片睡，stop() 能立刻生效"""
        t = time.time() + s
        while self._run and time.time() < t:
            time.sleep(min(0.05, max(0.0, t - time.time())))

    def start(self):
        if not self.available() or self._run:
            return False
        self._run = True
        self._thread = threading.Thread(target=self._loop, name="statusled")
        self._thread.daemon = True
        self._thread.start()
        return True

    def stop(self, leave_on=False):
        self._run = False
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        self.set(leave_on)
        return True

    def info(self):
        return "%s（%s 后端，gpio=%s，%s点亮%s）" % (
            self.pin, self.kind or "-", pin_number(self.pin),
            "低电平" if self.active_low else "高电平",
            "，写入失败 %d 次 ✗" % self.fail if self.fail else "")
