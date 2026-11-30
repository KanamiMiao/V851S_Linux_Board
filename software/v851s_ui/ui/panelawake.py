#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""panelawake.py —— 一次性修掉"屏隔一会黑一下 / 背光自己灭"（不再轮询 ✓）。

2026-09-24 现场定位（有据）：
    * fb0 里画面内容正常 ✓、`fb0/blank` 一直是 0 ✓、`/sys/class/backlight/` 为空 ✗
    * `dev_disp.c` 的 `DISP_BLANK` 分支里有 `pm_runtime_put()` + `disp_blank(true)`，
      而 `disp_lcd_backlight_disable()` 就在 blank 路径上 → **blank 会顺手关背光** ✓
    * 显示设备 `/sys/devices/platform/soc/5000000.disp` 的 `power/autosuspend_delay_ms = 0` ✗
      → **空闲即自动挂起** → 黑屏 + 背光灭 ✓（用户看到"红了一下就黑"就是这么来的）

正解（标准做法，一次生效、**零轮询零 CPU** ✓）：把该设备的 runtime PM 关掉 ——
    `echo on > <disp>/power/control`
外加一次 `FBIOBLANK(0)`（万一启动时已经被挂起/blank 了 ✓）。

注：`tools/S99gui` 里也会更早地设一次（开机即生效 ✓），这里是 app 侧的兜底 ✓。
"""
import fcntl
import os

FBIOBLANK = 0x4611
FB_DISP_CANDIDATES = ("/sys/devices/platform/soc/5000000.disp",)


def _disp_dev():
    """找出显示设备的 sysfs 目录（优先 5000000.disp，否则从 fb0 反查）"""
    for d in FB_DISP_CANDIDATES:
        if os.path.isdir(d):
            return d
    try:
        p = os.path.realpath("/sys/class/graphics/fb0")      # .../5000000.disp/graphics/fb0
        d = os.path.dirname(os.path.dirname(p))
        if os.path.isdir(d):
            return d
    except (OSError, IOError):
        pass
    return None


class PanelAwake(object):
    """一次性把"显示设备 runtime 自动挂起"关掉 + 必要时 unblank（没有线程、没有轮询 ✓）"""

    def __init__(self, fb="/dev/fb0"):
        self.fb = fb
        self.dev = None
        self.notes = []

    def available(self):
        return os.path.exists(self.fb)

    def start(self):
        """做那两件事；返回 True = 至少做了点什么"""
        done = False
        self.dev = _disp_dev()
        ctl = os.path.join(self.dev, "power/control") if self.dev else None
        if ctl and os.access(ctl, os.W_OK):
            try:
                with open(ctl, "w") as f:
                    f.write("on")
                self.notes.append("已关闭显示设备 runtime 自动挂起（%s = on）" % os.path.dirname(ctl))
                done = True
            except (OSError, IOError) as e:
                self.notes.append("写 %s 失败：%s" % (ctl, e))
        elif ctl:
            self.notes.append("%s 不可写（跳过）" % ctl)
        else:
            self.notes.append("没找到显示设备节点（跳过）")

        # 2026-11-18: 只在显示真的被 blank 掉时才 unblank。
        # 1) 显示已亮时再做 FBIOBLANK(0) 会触发 disp 重挂载（disp_device_attached_and_enable），
        #    与 MPP VO 视频层并存时会把 DE 冻住（lcd fps 掉到 8.x、disp irq 停止增长）；
        # 2) 但显示被 blank 后如果不再 unblank，屏幕会一直黑（attr/sys 为空），
        #    所以这里先读 attr/sys 判断：空 = 已 blank -> unblank。
        disp_on = False
        try:
            with open("/sys/class/disp/disp/attr/sys") as _df:
                disp_on = bool(_df.read().strip())
        except (OSError, IOError):
            disp_on = False
        if disp_on:
            self.notes.append("显示已亮，跳过 FBIOBLANK（避免触发 disp 重挂载）")
            return done
        try:
            fd = os.open(self.fb, os.O_RDWR)
            try:
                fcntl.ioctl(fd, FBIOBLANK, 0)
                self.notes.append("显示被 blank，已 unblank 一次（FBIOBLANK 0）")
                done = True
            finally:
                os.close(fd)
        except (OSError, IOError) as e:
            self.notes.append("FBIOBLANK 失败：%s" % e)
        return done

    def stop(self):
        return None                                  # 一次性，无需收尾 ✓

    def info(self):
        return "一次性修复（" + "；".join(self.notes) + "）"
