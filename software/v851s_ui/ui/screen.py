# -*- coding: utf-8 -*-
"""屏幕抽象：真机走 /dev/fb0（mmap），host 走离屏缓冲（可导出 PPM/PNG 供预览）。

设计要点（对应设计文档 §5/§10）：
  * 所有绘制先落到紧凑的 self.buf（row-major，4 B/px），再按脏矩形 blit 到 fb；
  * 行级操作用切片赋值（buf[a:b] = row * n），避免 Python 逐像素循环；
  * 真机 fb 可能有 stride（xres_v != xres），blit 时按行处理。

颜色一律 0xAARRGGBB。
"""
import fcntl
import mmap
import os
import struct
import subprocess


class Screen(object):
    FBIOGET_VSCREENINFO = 0x4600
    KDSETMODE = 0x4B3A        # 控制台 ioctl：设置文本/图形模式
    KDGETMODE = 0x4B3B
    KD_GRAPHICS = 0x1
    KD_TEXT = 0x0

    def __init__(self, path="/dev/fb0", offscreen=None, width=480, height=800):
        """offscreen=True/False 强制离屏或真机；None = 能打开 fb 就用真机。"""
        self.path = path
        self.fd = None
        self.mm = None
        self.stride = width
        self.bpp = 32
        self.mode = "offscreen"
        self.tty_fd = None
        self._kd_saved = None
        self.verify = False       # True = 每次 blit 后回读校验（排查写入是否生效）
        self.rotate = 0           # 0=正常；180=倒装（屏幕转 180°，按键在 App 层对调）

        if offscreen is None:
            offscreen = not os.path.exists(path)
        if not offscreen:
            try:
                self._open_fb(path)
                self.mode = "fbdev"
            except (OSError, IOError) as e:
                print("screen: 打开 %s 失败(%s)，改用离屏模式" % (path, e))
                offscreen = True
        if offscreen:
            self.w, self.h = width, height
            self.stride = width

        self.buf = bytearray(self.w * self.h * 4)
        # 离屏模式也准备一块"虚拟屏幕"：blit() 会描到这里，
        # 便于 host 上自检"局部刷新是否与整帧重绘一致"（不会碰真实设备）。
        self.fb = bytearray(self.stride * self.h * 4) if self.mode != "fbdev" else None

    def set_rotate(self, deg):
        """设置屏幕旋转：只支持 0/180（180 = 画面倒装，用于把设备倒过来用）。"""
        self.rotate = 180 if int(deg or 0) % 360 == 180 else 0
        return self.rotate

    def _rotated_bytes(self, buf=None):
        """整屏 180° 旋转后的字节（buf 里是 4B/像素，反转像素顺序即可）。"""
        import array
        a = array.array("I")
        a.frombytes(bytes(buf if buf is not None else self.buf))
        a.reverse()
        return a.tobytes()

    def _open_fb(self, path):
        self.fd = os.open(path, os.O_RDWR)
        vinfo = bytearray(160)
        fcntl.ioctl(self.fd, self.FBIOGET_VSCREENINFO, vinfo)
        v = struct.unpack_from("<40I", vinfo, 0)
        self.w, self.h = int(v[0]), int(v[1])
        self.bpp = int(v[6])
        self.stride = int(v[2]) or self.w      # xres_v 即行 stride
        size = self.stride * self.h * self.bpp // 8
        self._set_kd_graphics()
        try:
            self.mm = mmap.mmap(self.fd, size, mmap.PROT_READ | mmap.PROT_WRITE,
                                mmap.MAP_SHARED)
        except OSError:
            self.mm = None
            self.mode = "pwrite"
        if self.bpp != 32:
            raise RuntimeError("只支持 32bpp，实际 %d" % self.bpp)

    def _set_kd_graphics(self):
        """把当前控制台切成图形模式，避免内核 VT/光标在我们画面上打点。

        板子上实测：如果屏上有 fbterm / 控制台在跑，它会周期性重画自己的内容，
        导致 UI 的局部刷新区域被"抹掉"。KDSETMODE(KD_GRAPHICS) 可让 VT 停止输出；
        对独立的 fbterm 进程仍需先 kill（ui.sh 已处理）。
        """
        try:
            self.tty_fd = os.open("/dev/tty0", os.O_RDWR)
        except (OSError, IOError):
            try:
                self.tty_fd = os.open("/dev/tty", os.O_RDWR)
            except (OSError, IOError):
                self.tty_fd = None
                return
        try:
            self._kd_saved = fcntl.ioctl(self.tty_fd, self.KDGETMODE, 0)
            fcntl.ioctl(self.tty_fd, self.KDSETMODE, self.KD_GRAPHICS)
        except (OSError, IOError):
            self._kd_saved = None

    # ---------- 旋转（180°）辅助 ----------
    def _mir(self):
        return getattr(self, "rotate", 0) == 180

    def mirror_rect(self, x0, y0, x1, y1):
        if self._mir():
            return (self.w - 1 - x1, self.h - 1 - y1, self.w - 1 - x0, self.h - 1 - y0)
        return (x0, y0, x1, y1)

    def put_row(self, y, x, data):
        """把一行像素（bytes，4B/px）写到逻辑坐标 (x, y)；rotate=180 时自动镜像。

        所有"逐行写 buf"的地方（draw.py 的文字/透明绘制）都走这里，
        这样旋转只在写入时花一次小代价，不需要整屏反转（板上整屏反转 ~100ms）。
        """
        n = len(data)
        if n <= 0:
            return
        if self._mir():
            import array
            a = array.array("I")
            a.frombytes(bytes(data))
            a.reverse()
            data = a.tobytes()
            y = self.h - 1 - y
            x = self.w - x - n // 4
        if y < 0 or y >= self.h:
            return
        if x < 0:
            data = data[-x * 4:]
            n = len(data)
            x = 0
        if x + n // 4 > self.w:
            data = data[:(self.w - x) * 4]
            n = len(data)
        if n <= 0:
            return
        o = (y * self.w + x) * 4
        self.buf[o:o + n] = data

    # ---------- 基础图元 ----------
    def fill(self, color):
        """整屏填充：一次大切片赋值（比逐行快一个数量级）。"""
        row = color.to_bytes(4, "little") * self.w
        self.buf[:] = row * self.h

    def rect(self, x0, y0, x1, y1, color):
        """矩形填充（闭区间）。

        自动选更省的方向：窄矩形按"列"用跨步赋值，宽矩形按"行"赋值。
        窄而高的矩形（例如边框左右两侧、1px 竖线）如果逐行写会非常慢。
        """
        if x0 > x1 or y0 > y1:
            return
        if self._mir():
            x0, y0, x1, y1 = self.mirror_rect(x0, y0, x1, y1)
        x0 = max(0, x0); y0 = max(0, y0)
        x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
        if x0 > x1 or y0 > y1:
            return
        w = x1 - x0 + 1
        h = y1 - y0 + 1
        b = color.to_bytes(4, "little")
        buf = self.buf
        if w <= h:
            step = self.w * 4
            for x in range(x0, x1 + 1):
                base = (y0 * self.w + x) * 4
                for c in range(4):                     # 跨步切片按"字节"索引
                    o = base + c
                    buf[o:o + h * step:step] = b[c:c + 1] * h
        else:
            row = b * w
            n = len(row)
            for y in range(y0, y1 + 1):
                o = (y * self.w + x0) * 4
                buf[o:o + n] = row

    def punch(self, rect, fill=0x00000000):
        """把矩形挖成"透明洞"（A=0），让下层硬件层（MPP VO 视频层）透出来。

        原理（已在板上验证）：
          * fb0 那一层的 disp 配置是 `zorder=16, alpha_mode=0(PIXEL)`（见内核
            disp2/disp/dev_fb.c 的 fb_ready/var_to_disp_fb 附近），也就是**逐像素
            用我们写进去的第 4 字节当 alpha**；
          * 我们的 UI 正常绘制时 A=0xFF（不透明），所以盖住下面的视频层；
          * 把要放视频的矩形写成 A=0x00，该处就露出下方的视频层 —— 不用改内核、
            也不用 ARGB 换格式。

        注意：洞里的 RGB 也一起写 0（纯黑 + 全透明），这样即使底层没东西，
        看到的也是黑色而不是上一帧的残影。
        """
        x0, y0, x1, y1 = rect
        if x0 > x1 or y0 > y1:
            return
        if self._mir():
            x0, y0, x1, y1 = self.mirror_rect(x0, y0, x1, y1)
        x0 = max(0, x0); y0 = max(0, y0)
        x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
        if x0 > x1 or y0 > y1:
            return
        row = fill.to_bytes(4, "little") * (x1 - x0 + 1)
        n = len(row)
        buf = self.buf
        for y in range(y0, y1 + 1):
            o = (y * self.w + x0) * 4
            buf[o:o + n] = row

    def alpha_stats(self, rect):
        """返回矩形内 alpha 字节的 (最小, 最大, 非零个数)，用于自检"洞是不是真的挖透了"。"""
        x0, y0, x1, y1 = rect
        x0 = max(0, x0); y0 = max(0, y0)
        x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
        lo, hi, nz = 255, 0, 0
        buf = self.buf
        for y in range(y0, y1 + 1):
            base = (y * self.w + x0) * 4 + 3
            row = buf[base:base + (x1 - x0 + 1) * 4:4]
            if row:
                m = min(row); M = max(row)
                if m < lo:
                    lo = m
                if M > hi:
                    hi = M
                if M:
                    nz += sum(1 for v in row if v)
        return lo, hi, nz

    def readback_alpha_stats(self, rect):
        """从 fb 回读矩形内的 alpha 字节（验证"洞"真的写进了硬件缓冲）。"""
        x0, y0, x1, y1 = rect
        x0 = max(0, x0); y0 = max(0, y0)
        x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
        lo, hi, nz = 255, 0, 0
        n = (x1 - x0 + 1) * 4
        for y in range(y0, y1 + 1):
            try:
                os.lseek(self.fd, (y * self.stride + x0) * 4, os.SEEK_SET)
                got = os.read(self.fd, n)
            except (OSError, IOError):
                return (-1, -1, -1)
            if len(got) != n:
                return (-1, -1, -1)
            row = got[3::4]
            if row:
                m = min(row); M = max(row)
                if m < lo:
                    lo = m
                if M > hi:
                    hi = M
                if M:
                    nz += sum(1 for v in row if v)
        return lo, hi, nz

    def hline(self, x0, x1, y, color):
        self.rect(x0, y, x1, y, color)

    def vline(self, x, y0, y1, color):
        """竖线：跨步切片一次性写入（逐行赋值在 ARM 上很慢）。"""
        if x < 0 or x >= self.w:
            return
        y0 = max(0, y0); y1 = min(self.h - 1, y1)
        if y0 > y1:
            return
        n = y1 - y0 + 1
        b = color.to_bytes(4, "little")
        base = (y0 * self.w + x) * 4
        step = self.w * 4
        buf = self.buf
        for c in range(4):
            o = base + c
            buf[o:o + n * step:step] = b[c:c + 1] * n

    def border(self, x0, y0, x1, y1, color, t=1):
        self.rect(x0, y0, x1, y0 + t - 1, color)
        self.rect(x0, y1 - t + 1, x1, y1, color)
        self.rect(x0, y0, x0 + t - 1, y1, color)
        self.rect(x1 - t + 1, y0, x1, y1, color)

    def copy_rect(self, sx0, sy0, w, h, dx, dy):
        """区域整体搬移（列表滚动用）。同屏内存拷贝，从上到下/从下到上自动选方向。"""
        if w <= 0 or h <= 0:
            return
        src_row = w * 4
        buf = self.buf
        ys = range(h) if dy <= sy0 else range(h - 1, -1, -1)
        for i in ys:
            so = ((sy0 + i) * self.w + sx0) * 4
            do = ((dy + i) * self.w + dx) * 4
            buf[do:do + src_row] = buf[so:so + src_row]

    # ---------- 输出 ----------
    def verify_rect(self, x0, y0, x1, y1, note=""):
        """写完后立刻用 read() 回读该矩形并与 buf 比对（排查"写没生效"）。

        板上真实情况：/dev/fb0 不支持 mmap，只能 write/pwrite；这里用于确认
        每一次局部刷新是否真的落到了 fb 内存（返回不同的像素数，-1 = 不支持）。
        """
        if self.fd is None:
            return -1
        n = (x1 - x0 + 1) * 4
        bad = 0
        for y in range(y0, y1 + 1):
            off = (y * self.stride + x0) * 4
            try:
                os.lseek(self.fd, off, os.SEEK_SET)
                got = os.read(self.fd, n)
            except (OSError, IOError) as e:
                print("verify %s: read 失败 %s" % (note, e))
                return -1
            so = (y * self.w + x0) * 4
            if got != bytes(self.buf[so:so + n]):
                bad += 1
        if bad:
            print("verify %-22s rect=(%d,%d,%d,%d) 回读不一致的行数=%d/%d"
                  % (note, x0, y0, x1, y1, bad, y1 - y0 + 1))
        return bad

    def blit(self, rect=None):
        """把 buf（或其中矩形）送到 fb。rect=(x0,y0,x1,y1) 闭区间，None=整屏。

        2026-11-21: 旋转不再在这里做 —— rotate=180 时由各个绘制图元/put_row
        写入时就镜像好（代价很小），所以 buf 里已经是"屏幕物理方向"的画面。
        """
        if self.mode == "offscreen":
            # 离屏：描到虚拟屏（自检用）；Surface 没有 fb 就直接跳过
            if self.fb is not None:
                if rect is None:
                    self.fb[0:self.w * self.h * 4] = self.buf
                else:
                    x0, y0, x1, y1 = rect
                    x0 = max(0, x0); y0 = max(0, y0)
                    x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
                    n = (x1 - x0 + 1) * 4
                    for y in range(y0, y1 + 1):
                        so = (y * self.w + x0) * 4
                        do = (y * self.stride + x0) * 4
                        self.fb[do:do + n] = self.buf[so:so + n]
            self.dirty = rect
            return
        if rect is None:
            x0, y0, x1, y1 = 0, 0, self.w - 1, self.h - 1
        else:
            x0, y0, x1, y1 = rect
            x0 = max(0, x0); y0 = max(0, y0)
            x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
        if x0 > x1 or y0 > y1:
            return
        n = (x1 - x0 + 1) * 4
        if self.mm is not None:
            if rect is None and self.stride == self.w:
                self.mm[0:self.w * self.h * 4] = self.buf
                if self.verify:
                    self.verify_rect(x0, y0, x1, y1, "mmap-full")
                return
            for y in range(y0, y1 + 1):
                so = (y * self.w + x0) * 4
                do = (y * self.stride + x0) * 4
                self.mm[do:do + n] = self.buf[so:so + n]
        else:
            rows = bytearray()
            pad = b"\x00" * ((self.stride - (x1 - x0 + 1)) * 4)
            for y in range(y0, y1 + 1):
                so = (y * self.w + x0) * 4
                rows += self.buf[so:so + n] + pad
            want = len(rows)
            got = os.pwrite(self.fd, bytes(rows), (y0 * self.stride + x0) * 4)
            if got != want:
                print("blit: pwrite 短写！想要 %d 实际 %d (rect=%s)"
                      % (want, got, (x0, y0, x1, y1)))
        if self.verify:
            self.verify_rect(x0, y0, x1, y1,
                             "full" if rect is None else "partial")

    def save_ppm(self, path):
        """导出 PPM(P6) 供 host 侧转 PNG 查看（stdlib only，板上也能导）。"""
        with open(path, "wb") as f:
            f.write(b"P6\n%d %d\n255\n" % (self.w, self.h))
            out = bytearray(self.w * self.h * 3)
            buf = self.buf
            for i in range(self.w * self.h):
                o = i * 4
                j = i * 3
                out[j] = buf[o + 2]      # R
                out[j + 1] = buf[o + 1]  # G
                out[j + 2] = buf[o]      # B
            f.write(bytes(out))

    def blit_surface(self, surf, x, y):
        """把一块 Surface 的内容拷到 buf 的 (x,y) 处（用于控件位图缓存）。"""
        n = surf.w * 4
        src = surf.buf
        for r in range(surf.h):
            so = r * n
            row = src[so:so + n]
            if self._mir():
                # 镜像：整块反向（行序 + 行内像素序）
                self.put_row(y + surf.h - 1 - r, x, src[(surf.h - 1 - r) * n:(surf.h - r) * n])
            else:
                do = ((y + r) * self.w + x) * 4
                self.buf[do:do + n] = row

    def dim(self, rect, shift=1):
        """整块变暗（用于弹窗/菜单遮罩）。用 bytes.translate 做，C 层速度。

        注意：**alpha 字节必须原样保留**。fb0 那一层是 `alpha_mode=PIXEL`（逐像素
        用第 4 字节当 alpha），如果把 A 也一起右移，255 会变成 127 —— 整块内容区
        立刻半透明、把下面的视频层透出来（实测过：菜单一开，预览就"透"进列表里）。
        所以只对 RGB 三个字节做移位，A 用切片单独写回。
        """
        x0, y0, x1, y1 = rect
        if self._mir():
            x0, y0, x1, y1 = self.mirror_rect(x0, y0, x1, y1)
        x0 = max(0, x0); y0 = max(0, y0)
        x1 = min(self.w - 1, x1); y1 = min(self.h - 1, y1)
        if x0 > x1 or y0 > y1 or shift <= 0:
            return
        table = bytes([v >> shift for v in range(256)])
        n = (x1 - x0 + 1) * 4
        buf = self.buf
        for y in range(y0, y1 + 1):
            o = (y * self.w + x0) * 4
            orig = bytes(buf[o:o + n])
            row = bytearray(orig.translate(table))
            row[3::4] = orig[3::4]            # alpha 保持（0 还是 0，255 还是 255）
            buf[o:o + n] = row

    def readback_diff(self):
        """回读整屏与 buf 对比，返回**不同的行数**（0 = 写的都在）。

        板子上 mmap 不可用（EINVAL），所以这里用 lseek+read 逐行读回。
        """
        n = self.w * 4
        diff = 0
        for y in range(self.h):
            off = y * self.stride * 4
            try:
                os.lseek(self.fd, off, os.SEEK_SET)
                got = os.read(self.fd, n)
            except (OSError, IOError):
                return -1
            if len(got) != n:
                diff += 1
                continue
            bo = y * n
            if got != bytes(self.buf[bo:bo + n]):
                diff += 1
        return diff

    def dump_fb_read(self, path):
        """用 read() 系统调用（不是 mmap）把 fb 读出来存成 PPM。

        与 mmap 读回对比，可判断"是写没进去"还是"读出来不对"。
        """
        total = self.stride * self.h * 4
        os.lseek(self.fd, 0, os.SEEK_SET)
        raw = bytearray()
        while len(raw) < total:
            chunk = os.read(self.fd, min(65536, total - len(raw)))
            if not chunk:
                break
            raw += chunk
        w, h = self.w, self.h
        out = bytearray(w * h * 3)
        for y in range(h):
            for x in range(w):
                o = (y * self.stride + x) * 4
                j = (y * w + x) * 3
                if o + 3 < len(raw):
                    out[j] = raw[o + 2]
                    out[j + 1] = raw[o + 1]
                    out[j + 2] = raw[o]
        with open(path, "wb") as f:
            f.write(b"P6\n%d %d\n255\n" % (w, h))
            f.write(bytes(out))
        return len(raw)

    def close(self):
        if self._kd_saved is not None and self.tty_fd is not None:
            try:
                fcntl.ioctl(self.tty_fd, self.KDSETMODE, self._kd_saved)
            except (OSError, IOError):
                pass
        if self.tty_fd is not None:
            try:
                os.close(self.tty_fd)
            except OSError:
                pass
            self.tty_fd = None
        if self.mm is not None:
            self.mm.close()
        if self.fd is not None:
            os.close(self.fd)


class Surface(object):
    """一块离屏小画布（与 Screen 有相同的绘制接口），用于控件位图缓存。

    典型用途：状态栏 / 提示栏内容不变时整块拷贝，避免每帧重新排版字形
    （板上每帧重画提示栏约 30ms，缓存后只剩 60 行拷贝约 3ms）。
    """

    def __init__(self, w, h):
        self.w = w
        self.h = h
        self.stride = w
        self.bpp = 32
        self.mode = "surface"
        self.fd = None
        self.mm = None
        self.tty_fd = None
        self._kd_saved = None
        self.buf = bytearray(w * h * 4)

    # 2026-11-21: 控件缓存画布也复用 Screen 的图元；它永远是"不旋转"的，
    # 所以补上 _mir/mirror_rect/put_row（否则 Screen.rect 里的 self._mir() 会 AttributeError）。
    def _mir(self):
        return False

    def mirror_rect(self, x0, y0, x1, y1):
        return (x0, y0, x1, y1)

    put_row = Screen.put_row

    fill = Screen.fill
    rect = Screen.rect
    hline = Screen.hline
    vline = Screen.vline
    border = Screen.border
    dim = Screen.dim
    save_ppm = Screen.save_ppm
    close = Screen.close
