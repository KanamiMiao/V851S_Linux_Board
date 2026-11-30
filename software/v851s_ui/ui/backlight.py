# -*- coding: utf-8 -*-
"""背光亮度（真背光，不是画面增强）：走 Allwinner disp 驱动的 ioctl。

为什么是这个接口（2026-09-20 现场查清楚的过程，别再走弯路）：
  * 板上**没有** `/sys/class/backlight`（没有标准的 backlight 设备）；
  * `/sys/class/pwm/pwmchip0` 虽然有 12 个通道，但 **export 通道 7 会失败** ——
    因为 dts 里 `lcd_pwm_used=1, lcd_pwm_ch=7`，**这个 PWM 已经被显示驱动占着**；
  * 板级 dts 里背光的真身就是这个：`lcd_backlight=150, lcd_pwm_freq=50000, lcd_pwm_max_limit=255`
    （屏幕 LEDK 由 PD8 即 PWM7 控制）；
  * 驱动 `drivers/video/fbdev/sunxi/disp2/disp/dev_disp.c` 里实现了：
      case DISP_LCD_SET_BRIGHTNESS (0x102) -> dispdev->set_bright(dispdev, ubuffer[1])
      case DISP_LCD_GET_BRIGHTNESS (0x103) -> ret = dispdev->get_bright(dispdev)
    参数约定：ioctl 的 arg 是**指向 unsigned long 数组的指针**（ubuffer[0]=屏号，ubuffer[1]=亮度）。
  板上实测：GET 原始 150 → SET 120 → GET 回读 120 → SET 40 → GET 回读 40 ✓（真的生效）。

⚠️ 注意：ioctl 命令号就是枚举值本身（驱动里是 `switch (cmd)`，没有 _IOW 编码），
   别自作聪明去算 _IOC 宏。
"""
import ctypes
import os

SET_BRIGHTNESS = 0x102
GET_BRIGHTNESS = 0x103
DEV = "/dev/disp"
MAX = 255                  # dts: lcd_pwm_max_limit = 255
BOOT_DEFAULT = 150         # dts: lcd_backlight = 150（开机默认值，别把默认观感改掉）
_ULONG4 = ctypes.c_ulong * 4
_LIBC = [None]


def _libc():
    if _LIBC[0] is None:
        lib = ctypes.CDLL("libc.so.6", use_errno=True)
        lib.ioctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p]
        lib.ioctl.restype = ctypes.c_int
        _LIBC[0] = lib
    return _LIBC[0]


def available():
    """板上有没有这个接口（没有就老老实实告诉用户，不装作能调）。"""
    return os.path.exists(DEV)


def _call(cmd, buf):
    try:
        fd = os.open(DEV, os.O_RDWR)
    except OSError as e:
        return None, str(e)
    try:
        r = _libc().ioctl(fd, cmd, ctypes.byref(buf))
        return r, ""
    finally:
        os.close(fd)


def get():
    """读当前背光值（0-255）；读不到返回 None。"""
    buf = _ULONG4(0, 0, 0, 0)
    r, err = _call(GET_BRIGHTNESS, buf)
    if err or r is None or r < 0:
        return None
    return int(r)


def set_level(value):
    """设背光亮度（0-255）。返回 (ok, 说明)。"""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return False, "亮度值不对：%r" % (value,)
    v = max(0, min(MAX, v))
    r, err = _call(SET_BRIGHTNESS, _ULONG4(0, v, 0, 0))
    if err:
        return False, err
    if r < 0:
        return False, "ioctl rc=%d" % r
    back = get()
    if back is None:
        return True, "已设为 %d（回读不到）" % v
    return True, "背光 %d/%d" % (back, MAX)


def percent_to_level(pct):
    """百分比 -> 0..255（设置里显示百分比，驱动要 0-255）。"""
    try:
        p = int(pct)
    except (TypeError, ValueError):
        return BOOT_DEFAULT
    return max(0, min(MAX, (MAX * max(0, min(100, p))) // 100))


def as_percent(value):
    """0..255 -> 百分比（用于显示真值）。"""
    if value is None:
        return "-"
    return "%d%%" % (int(value) * 100 // MAX)


if __name__ == "__main__":
    print("可用:", available(), "当前:", get(), as_percent(get()))
    if available():
        print(set_level(percent_to_level(60)))
        print("回读:", get(), as_percent(get()))
