# -*- coding: utf-8 -*-
"""板上真字体渲染：FreeType + ctypes（对外接口与内置点阵表**完全一致**）。

为什么需要它
------------
中文原来是「host 预生成点阵 + 内嵌」（ui/cjk16.py / ui/cjk24.py），因为板上
`/usr/share/fonts` 是空的、Python 也没有 PIL —— 没有光栅化手段。代价是**字集固定**，
新增文案或用户自己的书名/文件名就会显示 `?`（2026-09-20 真实事故）。

板上实测（2026-09-20）表明这条路走得通：
  * `/usr/lib/libfreetype.so.6` 存在（fbterm/fontconfig 带进镜像的）；
  * `ctypes.CDLL('libfreetype.so.6')` 成功，`FT_Init_FreeType / FT_New_Face /
    FT_Load_Char / FT_Set_Pixel_Sizes` 四个 API 都能取到；
  * 一套完整中文字体（uming.ttc）对 CJK 基本区覆盖 20992/20992 → **不再缺字**。

设计要点
--------
1. **格式与点阵表一致**：`W/H/ROW_BYTES/GLYPHS/ASCII/ASCII_W/ASCII_ROW_BYTES/ASCII_NATIVE`，
   所以 `ui/draw.py` 只换"取字模块"，布局代码一行不动。
2. **三级回退**：真字体 → 内置点阵 → `?`。字体文件缺失/损坏/FreeType 调用异常，
   一律回退点阵，**界面绝不崩**。
3. **风险关在盒子里**：`FT_GlyphSlotRec` 内存布局是版本相关的，定义对不上会读到垃圾。
   所以有 `selftest()`：渲染若干已知字符并校验墨点，**不过就整体弃用本模块**。
4. 渲染结果**按字符缓存**，界面固定文案在启动时预热，避免每帧重复光栅化。
"""
import ctypes
import threading
import ctypes.util
import glob
import os

# ---- FreeType 常量（freetype/ftimage.h、freetype/freetype.h）----
FT_LOAD_RENDER = 0x4
FT_LOAD_NO_BITMAP = 0x8     # ★不走字体内置点阵（我们要轮廓渲染，和 host 生成器一致）
FT_RENDER_MODE_NORMAL = 0
FT_RENDER_MODE_MONO = 2      # 1bpp（快：省掉灰度+阈值两步）
# FT_Bitmap.pixel_mode
FT_PIXEL_MODE_MONO = 1
FT_PIXEL_MODE_GRAY = 2
F26D6 = 64          # FreeType 用 26.6 定点数表示尺寸/距离


class FT_Generic(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("finalizer", ctypes.c_void_p)]


class FT_Vector(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class FT_BBox(ctypes.Structure):
    _fields_ = [("xMin", ctypes.c_long), ("yMin", ctypes.c_long),
                ("xMax", ctypes.c_long), ("yMax", ctypes.c_long)]


class FT_Glyph_Metrics(ctypes.Structure):
    _fields_ = [("width", ctypes.c_long), ("height", ctypes.c_long),
                ("horiBearingX", ctypes.c_long), ("horiBearingY", ctypes.c_long),
                ("horiAdvance", ctypes.c_long),
                ("vertBearingX", ctypes.c_long), ("vertBearingY", ctypes.c_long),
                ("vertAdvance", ctypes.c_long)]


class FT_Bitmap(ctypes.Structure):
    _fields_ = [("rows", ctypes.c_uint), ("width", ctypes.c_uint), ("pitch", ctypes.c_int),
                ("buffer", ctypes.c_void_p), ("num_grays", ctypes.c_ushort),
                ("pixel_mode", ctypes.c_ubyte), ("palette_mode", ctypes.c_ubyte),
                ("palette", ctypes.c_void_p)]


class FT_Outline(ctypes.Structure):
    _fields_ = [("n_contours", ctypes.c_short), ("n_points", ctypes.c_short),
                ("points", ctypes.c_void_p), ("tags", ctypes.c_void_p),
                ("contours", ctypes.c_void_p), ("flags", ctypes.c_int)]


class FT_GlyphSlotRec(ctypes.Structure):
    _fields_ = [("library", ctypes.c_void_p), ("face", ctypes.c_void_p),
                ("next", ctypes.c_void_p), ("reserved", ctypes.c_uint),
                ("generic", FT_Generic), ("metrics", FT_Glyph_Metrics),
                ("linearHoriAdvance", ctypes.c_long), ("linearVertAdvance", ctypes.c_long),
                ("advance", FT_Vector), ("format", ctypes.c_ulong),
                ("bitmap", FT_Bitmap), ("bitmap_left", ctypes.c_int),
                ("bitmap_top", ctypes.c_int), ("outline", FT_Outline),
                ("num_subglyphs", ctypes.c_uint), ("subglyphs", ctypes.c_void_p),
                ("control_data", ctypes.c_void_p), ("control_len", ctypes.c_long),
                ("lsb_delta", ctypes.c_long), ("rsb_delta", ctypes.c_long),
                ("other", ctypes.c_void_p), ("internal", ctypes.c_void_p)]


class FT_Size_Metrics(ctypes.Structure):
    _fields_ = [("x_ppem", ctypes.c_ushort), ("y_ppem", ctypes.c_ushort),
                ("x_scale", ctypes.c_long), ("y_scale", ctypes.c_long),
                ("ascender", ctypes.c_long), ("descender", ctypes.c_long),
                ("height", ctypes.c_long), ("max_advance", ctypes.c_long)]


class FT_SizeRec(ctypes.Structure):
    _fields_ = [("face", ctypes.c_void_p), ("generic", FT_Generic),
                ("metrics", FT_Size_Metrics), ("internal", ctypes.c_void_p)]


class FT_FaceRec(ctypes.Structure):
    _fields_ = [("num_faces", ctypes.c_long), ("face_index", ctypes.c_long),
                ("face_flags", ctypes.c_long), ("style_flags", ctypes.c_long),
                ("num_glyphs", ctypes.c_long),
                ("family_name", ctypes.c_char_p), ("style_name", ctypes.c_char_p),
                ("num_fixed_sizes", ctypes.c_int), ("available_sizes", ctypes.c_void_p),
                ("num_charmaps", ctypes.c_int), ("charmaps", ctypes.c_void_p),
                ("generic", FT_Generic), ("bbox", FT_BBox),
                ("units_per_EM", ctypes.c_ushort), ("ascender", ctypes.c_short),
                ("descender", ctypes.c_short), ("height", ctypes.c_short),
                ("max_advance_width", ctypes.c_short), ("max_advance_height", ctypes.c_short),
                ("underline_position", ctypes.c_short), ("underline_thickness", ctypes.c_short),
                ("glyph", ctypes.c_void_p), ("size", ctypes.POINTER(FT_SizeRec)),
                ("charmap", ctypes.c_void_p)]


# ---- 库加载（只做一次）----
_LIB = [None, ""]


def load_lib():
    """加载 FreeType，返回 (lib, 说明)；失败时 lib 为 None。"""
    if _LIB[0] is not None or _LIB[1]:
        return _LIB[0], _LIB[1]
    cands = []
    try:
        found = ctypes.util.find_library("freetype")
        if found:
            cands.append(found)
    except Exception:
        pass
    cands += ["libfreetype.so.6", "libfreetype.so"]
    cands += sorted(glob.glob("/usr/lib/*/libfreetype.so.6"))
    cands += sorted(glob.glob("/usr/lib/libfreetype.so.6"))
    cands += sorted(glob.glob("/lib/*/libfreetype.so.6"))
    err = ""
    for name in cands:
        try:
            lib = ctypes.CDLL(name)
        except OSError as e:
            err = str(e)
            continue
        need = ("FT_Init_FreeType", "FT_New_Face", "FT_Set_Pixel_Sizes",
                "FT_Load_Char", "FT_Render_Glyph", "FT_Get_Char_Index")
        miss = [n for n in need if not hasattr(lib, n)]
        if miss:
            err = "缺符号: %s" % ",".join(miss)
            continue
        lib.FT_Init_FreeType.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        lib.FT_New_Face.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long,
                                    ctypes.POINTER(ctypes.c_void_p)]
        lib.FT_Set_Pixel_Sizes.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        lib.FT_Load_Char.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int32]
        lib.FT_Render_Glyph.argtypes = [ctypes.c_void_p, ctypes.c_int32]
        lib.FT_Get_Char_Index.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.FT_Get_Char_Index.restype = ctypes.c_uint
        _LIB[0], _LIB[1] = lib, name
        return lib, name
    _LIB[1] = err or "没有 libfreetype.so.6"
    return None, _LIB[1]


# ---- 字体文件从哪来 ----
# 顺序 = 优先顺序：用户丢在 UDISK 的 > 镜像随附的 > 系统里的
FONT_DIRS = ("/mnt/UDISK/fonts", "/usr/share/v851s_ui/fonts",
             "/usr/share/fonts/truetype/arphic", "/usr/share/fonts/opentype/noto",
             "/usr/share/fonts")
FONT_EXTS = (".ttc", ".ttf", ".otf", ".otc")
# 开箱字体（随镜像发布的 subset，见 tools/make_font_subset.py）
BUNDLED = ("/mnt/UDISK/fonts/v851s-cjk.ttf", "/usr/share/v851s_ui/fonts/v851s-cjk.ttf")
# 字号 -> (格子 px, 二值化阈值, ASCII 字号 px, ASCII 格子宽)
#   阈值/ASCII 字号沿用 tools/gen_cjk.py 里调好的值，保证换字体后观感接近
SIZE_SPEC = {16: (16, 96, 13, 8), 24: (24, 110, 20, 12)}


def size_spec(size):
    """任意字号的规格（格子/阈值/ASCII 字号/ASCII 宽）。

    16/24 用 gen_cjk.py 调好的固定值；其它字号（小说字号设置）按同一比例推算：
    ASCII 字号 ≈ 0.8×格子（和 16->13、24->20 一致），半角宽 = 格子/2。
    """
    if size in SIZE_SPEC:
        return SIZE_SPEC[size]
    thr = 96 if size <= 20 else 110
    return (size, thr, max(6, int(round(size * 0.8))), max(4, size // 2))
# 字号 -> 基线所在行（= tools/gen_cjk.py 里 plan_baseline 的产物）
BASELINE = {16: 14, 24: 20}


def scan_fonts(dirs=None):
    """列出可用字体文件（按目录顺序去重）。"""
    out, seen = [], set()
    for d in (dirs or FONT_DIRS):
        if not os.path.isdir(d):
            continue
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in names:
            if fn.lower().endswith(FONT_EXTS):
                p = os.path.join(d, fn)
                if p not in seen:
                    seen.add(p)
                    out.append(p)
    return out


def bundled_font():
    for p in BUNDLED:
        if os.path.exists(p):
            return p
    return None


# 拉丁伴字体：主字体没有西文字形时用它。
# 为什么需要：像 DroidSansFallbackFull 这种"纯 CJK 回退字体"**没有拉丁字形**，
# 直接渲染 ASCII 会全变成 .notdef（Droid 那套画出来像 'u'）—— 实测就是版本号变 "uuuuuu"。
LATIN_BUNDLED = ("/mnt/UDISK/fonts/v851s-latin.ttf",
                 "/usr/share/v851s_ui/fonts/v851s-latin.ttf")
LATIN_FALLBACKS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                   "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                   "/usr/share/fonts/truetype/droid/DroidSans.ttf")


def latin_font():
    """拉丁伴字体路径（没有就 None，上层再退到内置 ASCII 点阵）。"""
    for p in LATIN_BUNDLED:
        if os.path.exists(p):
            return p
    for p in LATIN_FALLBACKS:
        if os.path.exists(p):
            return p
    return None


def default_font():
    """兜底：优先 UDISK 用户放的，其次系统中文衬线。"""
    found = scan_fonts()
    for p in found:
        if p.startswith("/mnt/UDISK/fonts/"):
            return p
    for cand in ("/usr/share/fonts/truetype/arphic/uming.ttc",
                 "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        if os.path.exists(cand):
            return cand
    return found[0] if found else None


def resolve_font(value):
    """把设置取值解析成字体文件路径。

      "builtin" -> None（明确要用内置点阵）
      "auto"/空 -> 随镜像带的 subset，没有就用系统字体
      其它      -> 当成路径（也允许只写文件名，会在字体目录里找）
    """
    if value == "builtin":
        return None
    if not value or value in ("auto", "none"):
        return bundled_font() or default_font()
    if os.path.exists(value):
        return value
    for d in FONT_DIRS:
        p = os.path.join(d, value)
        if os.path.exists(p):
            return p
        for ext in FONT_EXTS:                  # 也允许只写主名（设置里存的就是短名）
            p = os.path.join(d, value + ext)
            if os.path.exists(p):
                return p
    return None


class Face(object):
    """一个字体实例；按 (字符, 格子宽, 格子高, 阈值) 缓存渲染结果。"""

    def __init__(self, path, px, index=0, lib=None):
        self.path = path
        self.index = index
        self.lib, self.libname = (lib, "已加载") if lib else load_lib()
        if self.lib is None:
            raise OSError("FreeType 不可用：%s" % self.libname)
        self.ft = ctypes.c_void_p()
        if self.lib.FT_Init_FreeType(ctypes.byref(self.ft)) != 0:
            raise OSError("FT_Init_FreeType 失败")
        self.face = ctypes.c_void_p()
        rc = self.lib.FT_New_Face(self.ft, path.encode("utf-8"), index,
                                  ctypes.byref(self.face))
        if rc != 0:
            self.close()
            raise OSError("打不开字体 %s (index=%d) rc=%d" % (path, index, rc))
        self._px = None
        self._cache = {}
        self.set_px(px)

    # ---- 生命周期 ----
    def close(self):
        if getattr(self, "face", None):
            try:
                self.lib.FT_Done_Face(self.face)
            except Exception:
                pass
            self.face = None
        if getattr(self, "ft", None):
            try:
                self.lib.FT_Done_FreeType(self.ft)
            except Exception:
                pass
            self.ft = None

    # ---- 信息 ----
    @property
    def rec(self):
        return ctypes.cast(self.face, ctypes.POINTER(FT_FaceRec)).contents

    @property
    def family(self):
        try:
            return (self.rec.family_name or b"").decode("utf-8", "ignore")
        except Exception:
            return ""

    @property
    def style(self):
        try:
            return (self.rec.style_name or b"").decode("utf-8", "ignore")
        except Exception:
            return ""

    def label(self):
        return ("%s %s" % (self.family or os.path.basename(self.path), self.style)).strip()

    def set_px(self, px):
        """设定渲染像素高（ASCII 与中文用不同字号，会来回切，所以带缓存判断）。"""
        if px == self._px:
            return
        if self.lib.FT_Set_Pixel_Sizes(self.face, 0, px) != 0:
            raise OSError("FT_Set_Pixel_Sizes(%d) 失败" % px)
        self._px = px
        self._cache = {}

    def metrics(self):
        """(ascender, descender) px（FreeType 给的是 26.6 定点）。"""
        m = ctypes.cast(self.face, ctypes.POINTER(FT_FaceRec)).contents.size.contents.metrics
        return (int(m.ascender) // F26D6, int(m.descender) // F26D6)

    def has_glyph(self, ch):
        """字体里**真的**有没有这个字？

        ★关键：没有时 `FT_Load_Char` 也会成功，但给的是 **.notdef** 字形 —— 不同字体的
        .notdef 长得不一样（DroidSansFallback 画出来像小写的 'u'）。不判这一下，缺字
        就会变成"一屏 uuuuuu"：2026-09-20 用户实测就是这样（版本号 v0.4.0 全变 u ✗）。
        """
        if self.face is None:
            return False
        try:
            return self.lib.FT_Get_Char_Index(self.face, ord(ch)) != 0
        except Exception:
            return False

    # ---- 渲染 ----
    def gray(self, ch):
        """加载并渲染成**每像素一字节**的灰度：返回 (rows, width, pitch, buf, left, top)。

        ★三个关键点（都是实测踩出来的）：
          1. 先用 `FT_Get_Char_Index` 判"有没有这个字"，没有就返回 None（交给上层回退），
             否则会画出 .notdef（见 has_glyph 的注释）。
          2. 用 `FT_LOAD_NO_BITMAP` 忽略字体内置点阵，再 `FT_Render_Glyph(NORMAL)` ——
             否则 `FT_LOAD_RENDER` 对带内置点阵的字体（文鼎 ttc 就是）会直接给 **MONO 1bpp**，
             像素只有 0/1，按阈值 96 判定就会"整字无墨点"，什么都画不出来。
          3. 归一化成 1 字节/像素（MONO 自己展开成 0/255），上层就不用管 pixel_mode 了。
        """
        if self.face is None:
            return None
        if not self.has_glyph(ch):
            return None
        if self.lib.FT_Load_Char(self.face, ord(ch), FT_LOAD_NO_BITMAP) != 0:
            return None
        slot_ptr = self.rec.glyph
        # 渲染成灰度图（NORMAL = 抗锯齿 8bpp；失败也没关系，下面按 pixel_mode 兜住）
        try:
            self.lib.FT_Render_Glyph(slot_ptr, FT_RENDER_MODE_NORMAL)
        except Exception:
            pass
        slot = ctypes.cast(slot_ptr, ctypes.POINTER(FT_GlyphSlotRec)).contents
        bm = slot.bitmap
        if not bm.buffer or not bm.rows or not bm.width:
            return None
        rows, width, pitch = int(bm.rows), int(bm.width), int(bm.pitch)
        mode = int(bm.pixel_mode)
        left, top = int(slot.bitmap_left), int(slot.bitmap_top)
        if mode == FT_PIXEL_MODE_MONO:
            # 2026-11-20: 直接返回 1bpp 原始位（MSB 在左），由 cell() 用 int 位运算打包
            rb = (width + 7) // 8
            pitch = abs(pitch or rb)
            raw = ctypes.string_at(bm.buffer, rows * pitch)
            return (rows, width, pitch, raw, left, top, 1)
        if mode != FT_PIXEL_MODE_GRAY:                 # GRAY2/GRAY4/BGRA 等：不支持
            return None
        buf = ctypes.string_at(bm.buffer, rows * abs(pitch))
        return (rows, width, pitch, buf, left, top, 2)

    # 阈值查找表：>= threshold 的像素 -> b"1"，否则 b"0"（bytes.translate 是 C 层操作）
    _CELL_TBL = None
    _CELL_THR = None

    def cell(self, ch, cell_w, cell_h, baseline, threshold):
        """把字符渲染进 cell_w×cell_h 的 1bpp 格子（行优先、MSB 在左、按基线对齐）。

        2026-11-20 性能重写：原来逐像素 Python 双重循环（8.4ms/字，一页 300 字要 2.5s）。
        改成"灰度行 -> bytes.translate 阈值 -> int(二进制串) 压位 -> 移位合并 -> to_bytes"，
        全部是 C 层操作，实测降到 ~0.1ms/字量级。
        """
        key = (ch, cell_w, cell_h, threshold)
        cached = self._cache.get(key, _CACHE_MISS)
        if cached is not _CACHE_MISS:
            return cached
        got = self.gray(ch)
        if got is None:
            self._cache[key] = None
            return None
        rows, width, pitch, buf, _left, top, mode = got
        cls = Face
        if cls._CELL_TBL is None or cls._CELL_THR != threshold:
            tbl = bytearray(256)
            for v in range(256):
                tbl[v] = 49 if v >= threshold else 48     # b"1" / b"0"
            Face._CELL_TBL = bytes(tbl)
            Face._CELL_THR = threshold
        tbl = cls._CELL_TBL
        row_bytes = (cell_w + 7) // 8
        x0 = (cell_w - width) // 2
        y0 = baseline - top
        # 裁剪水平范围（字形可能比格子宽/偏左）
        if x0 + width <= 0 or x0 >= cell_w:
            self._cache[key] = None
            return None
        clip_l = -x0 if x0 < 0 else 0
        clip_r = width - (x0 + width - cell_w) if x0 + width > cell_w else width
        if clip_r <= clip_l:
            self._cache[key] = None
            return None
        usable = clip_r - clip_l
        shift = row_bytes * 8 - (x0 + clip_l + usable)      # 放到行内右对齐位置
        out_rows = [0] * cell_h
        ink = 0
        for y in range(rows):
            ty = y0 + y
            if ty < 0 or ty >= cell_h:
                continue
            base = y * abs(pitch)
            if mode == 1:                                   # 1bpp：直接位运算
                start = base + (clip_l >> 3)
                endb = base + ((clip_r + 7) >> 3)
                bits = int.from_bytes(buf[start:endb], "big")
                skip = (clip_l & 7)
                bits >>= skip
                bits &= (1 << usable) - 1
            else:                                           # 8bpp 灰度：阈值翻译
                row = buf[base + clip_l:base + clip_r]
                bits = int(row.translate(tbl), 2)
            out_rows[ty] |= bits << shift
            ink += bin(bits).count("1")
        if ink == 0:
            self._cache[key] = None
            return None
        data = b"".join(v.to_bytes(row_bytes, "big") for v in out_rows)
        if len(self._cache) > 5000:
            self._cache.clear()
        self._cache[key] = data
        return data

    @staticmethod
    def ink(data):
        return sum(bin(b).count("1") for b in data)


class _LazyMap(object):
    """只实现 ui/draw.py 用到的两件事：`ch in map` 和 `map[ch]`（按需渲染）。"""

    def __init__(self, mod, ascii_):
        self.mod = mod
        self.ascii_ = ascii_
        self._d = {}

    def __getitem__(self, ch):
        if ch not in self._d:
            try:
                self._d[ch] = self.mod.render(ch, self.ascii_)
            except Exception:
                self._d[ch] = None
        return self._d[ch]

    def __contains__(self, ch):
        return self[ch] is not None

    def get(self, ch, default=None):
        v = self[ch]
        return default if v is None else v

    def has(self, ch):
        """已经渲染过了吗（不触发渲染）—— 给预热带路。"""
        return ch in self._d and self._d[ch] is not None

    def keys(self):
        return list(self._d.keys())

    def __len__(self):
        return len(self._d)

    def __iter__(self):
        return iter(self._d)


class FontModule(object):
    """与 ui/cjk16.py / ui/cjk24.py **接口完全相同**的替身（GLYPHS/ASCII 懒渲染）。"""

    def __init__(self, face, size):
        self.face = face
        self.size = size
        self.W, self.threshold, self.ascii_px, self.ASCII_W = size_spec(size)
        self.H = self.W
        self.ROW_BYTES = (self.W + 7) // 8
        self.ASCII_ROW_BYTES = (self.ASCII_W + 7) // 8
        self.ASCII_NATIVE = True
        self.MISSING = ""
        self.baseline = BASELINE.get(size, self.H - 4)
        self.GLYPHS = _LazyMap(self, False)
        self.ASCII = _LazyMap(self, True)
        try:
            self._disk = _DiskCache(self)
        except Exception:
            self._disk = None

    def __repr__(self):
        return "<FontModule %s %dpx>" % (os.path.basename(self.face.path), self.size)

    def render(self, ch, ascii_):
        """取字形：磁盘缓存 → 主字体 → 拉丁伴字体 → 内置点阵。
        （全程持 _GLYPH_LOCK：FreeType 非线程安全，后台预渲染与 UI 绘制必须串行。）"""
        with _GLYPH_LOCK:
            return self._render_locked(ch, ascii_)

    def _render_locked(self, ch, ascii_):
        """取字形：磁盘缓存 → 主字体 → 拉丁伴字体 → 内置点阵（调用方已持锁）。"""
        key = (ch, bool(ascii_))
        hit = _CACHE_MISS
        if _DISK_ENABLED and getattr(self, "_disk", None) is not None:
            try:
                hit = self._disk.get(key)
            except Exception:
                hit = _CACHE_MISS
        if hit is not _CACHE_MISS:
            return hit
        if self.face.has_glyph(ch):
            data = self._render_with(self.face, ch, ascii_)
            if data is not None and getattr(self, "_disk", None) is not None:
                try:
                    self._disk.put(key, data)
                except Exception:
                    pass
            return data
        lat = _STATE.get("latin_face")
        if lat is not None and lat.has_glyph(ch):
            return self._render_with(lat, ch, ascii_)
        return self._render_from_table(ch, ascii_)

    def _render_with(self, face, ch, ascii_):
        """在指定字体上渲染（ASCII 用较小字号，沿用 gen_cjk.py 调好的比例）。

        ★2026-11-21 修复：configure() 只建了一个 Face（字号=16），所有 FontModule 共用它，
        但原来只有 ASCII 分支会 set_px → **24px 的字其实是拿 16px 字形塞进 24px 格子**，
        全界面文字都比预期小。现在非 ASCII 也先 set_px(self.W)。
        """
        if ascii_:
            face.set_px(self.ascii_px)
            try:
                return face.cell(ch, self.ASCII_W, self.H, self.baseline, self.threshold)
            finally:
                face.set_px(self.W)
        if getattr(face, "_px", None) != self.W:
            face.set_px(self.W)
        return face.cell(ch, self.W, self.H, self.baseline, self.threshold)

    def _render_from_table(self, ch, ascii_):
        """最后一路：内置点阵表（ASCII 全有；中文只有界面固定文案那 448 字）。"""
        try:
            from . import cjk16, cjk24
        except ImportError:
            return None
        tbl = cjk16 if self.size == 16 else (cjk24 if self.size == 24 else None)
        if tbl is None:
            return None
        return tbl.ASCII.get(ch) if ascii_ else tbl.GLYPHS.get(ch)


# ---- 全局状态（ui/draw.py 通过 active_module() 取）----
_CACHE_MISS = object()

# 2026-11-20: FreeType 的 FT_Face 不是线程安全的 —— 后台预渲染线程和 UI 线程
# 同时调 render() 会 segfault（实测"进小说必崩"）。所有字形操作串行化。
_GLYPH_LOCK = threading.Lock()

# ---- 字形磁盘缓存（2026-11-27 重写版） --------------------------------------
# 旧实现（2026-11-20）为什么被禁用：所有字号共用一个 _DISK dict、只 load 第一个字号，
# 保存时把不同字号/不同参数的字形混写进同一个文件 → 读到后字形错位/花屏。
# 现在每个 FontModule 一个独立缓存文件，签名包含：字体路径+mtime、字号、格子宽高、
# ASCII 宽、阈值、基线；文件带 magic/版本/签名/CRC，写用 tmp+fsync+replace。
# 任何校验失败 → 整个文件丢弃（重新渲染），绝不把坏数据画到屏上。
_DISK_DIR = os.environ.get("V851S_GLYPH_DIR", "/mnt/UDISK/.glyph_cache2")
_DISK_ENABLED = os.environ.get("V851S_DISK_GLYPH", "1") != "0"
_DISK_MAGIC = b"MGC2"
_DISK_VER = 2
_DISK_MAX = 6000          # 单个字号最多缓存的字数（内存/文件上限）
_flush_registry = []


def _disk_sig(face, size, W, H, ASCII_W, threshold, baseline):
    """缓存签名：任何一项变了都不复用旧字形（旧文件不会被读到）。"""
    import hashlib
    import json
    try:
        st = os.stat(face.path)
        mtime, fsize = int(st.st_mtime), int(st.st_size)
    except (OSError, IOError):
        mtime, fsize = 0, 0
    meta = {"ver": _DISK_VER, "font": os.path.realpath(face.path), "mtime": mtime,
            "fsize": fsize, "size": int(size), "W": int(W), "H": int(H),
            "ascii_w": int(ASCII_W), "thr": int(threshold), "baseline": int(baseline)}
    raw = json.dumps(meta, sort_keys=True).encode("utf-8")
    return raw, hashlib.sha1(raw).hexdigest()[:16]


class _DiskCache(object):
    """一个 FontModule 的字形磁盘缓存（懒加载、原子保存、CRC 校验）。"""

    def __init__(self, mod):
        self.mod = mod
        self.path = None
        self.data = {}
        self.dirty = 0
        self.loaded = False
        self.failed = False
        try:
            raw, tag = _disk_sig(mod.face, mod.size, mod.W, mod.H, mod.ASCII_W,
                                 mod.threshold, mod.baseline)
            self.meta = raw
            os.makedirs(_DISK_DIR, exist_ok=True)
            self.path = os.path.join(_DISK_DIR, "%s_%d.bin" % (tag, mod.size))
        except Exception:
            self.failed = True
        _flush_registry.append(self)

    # -- 读 --
    def get(self, key):
        if self.failed:
            return _CACHE_MISS
        if not self.loaded:
            self._load()
        return self.data.get(key, _CACHE_MISS)

    def _load(self):
        self.loaded = True
        if not self.path or not os.path.exists(self.path):
            return
        try:
            import pickle
            import struct
            import zlib
            with open(self.path, "rb") as f:
                blob = f.read()
            if len(blob) < 16 or blob[:4] != _DISK_MAGIC or blob[4] != _DISK_VER:
                raise ValueError("magic/ver")
            mlen = struct.unpack("<I", blob[5:9])[0]
            if mlen <= 0 or 9 + mlen + 4 > len(blob):
                raise ValueError("meta len")
            meta = blob[9:9 + mlen]
            if meta != self.meta:
                raise ValueError("signature")
            crc = struct.unpack("<I", blob[9 + mlen:13 + mlen])[0]
            payload = blob[13 + mlen:]
            if zlib.crc32(payload) & 0xffffffff != crc:
                raise ValueError("crc")
            d = pickle.loads(payload)
            if not isinstance(d, dict):
                raise ValueError("payload")
            self.data = d
        except Exception:
            # 坏文件/旧版本/字体变了：丢弃（留着会一直报错）
            self.data = {}
            try:
                os.unlink(self.path)
            except OSError:
                pass

    # -- 写 --
    def put(self, key, data):
        if self.failed:
            return
        if key not in self.data:
            if len(self.data) >= _DISK_MAX:
                return
            self.data[key] = data
            self.dirty += 1
            if self.dirty >= 200:
                self.save()

    def save(self):
        if self.failed or not self.dirty or not self.path:
            return False
        tmp = self.path + ".tmp"
        try:
            import pickle
            import struct
            import zlib
            payload = pickle.dumps(self.data, protocol=2)
            with open(tmp, "wb") as f:
                f.write(_DISK_MAGIC)
                f.write(bytes((_DISK_VER,)))
                f.write(struct.pack("<I", len(self.meta)))
                f.write(self.meta)
                f.write(struct.pack("<I", zlib.crc32(payload) & 0xffffffff))
                f.write(payload)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp, self.path)
            self.dirty = 0
            return True
        except (OSError, IOError):
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False


def disk_flush_all():
    """把各字号的新字形写盘（GUI 退出/定时调用）。返回写入成功的文件数。"""
    n = 0
    for c in list(_flush_registry):
        try:
            if c.save():
                n += 1
        except Exception:
            pass
    return n


def disk_stats():
    out = {}
    for c in list(_flush_registry):
        try:
            out[c.mod.size] = {"glyphs": len(c.data), "dirty": c.dirty,
                               "file": os.path.basename(c.path or "")}
        except Exception:
            pass
    return out


_STATE = {"face": None, "mods": {}, "font": None, "reason": "未初始化", "enabled": False}
DEFAULT_SIZES = (16, 24)


def configure(value="auto", sizes=DEFAULT_SIZES, force=False):
    """按设置值准备字体。返回 (ok, 说明)；ok=False 时上层应回退点阵。"""
    if not force and _STATE["enabled"] and _STATE["font"] == value:
        return True, _STATE["reason"]
    close()
    path = resolve_font(value)
    if not path:
        _STATE["reason"] = "没找到字体文件（丢到 /mnt/UDISK/fonts 即可）"
        return False, _STATE["reason"]
    try:
        face = Face(path, sizes[0])
    except OSError as e:
        _STATE["reason"] = "%s" % e
        return False, _STATE["reason"]
    _STATE["face"] = face
    _STATE["font"] = value
    _STATE["mods"] = dict((s, FontModule(face, s)) for s in sizes if s in SIZE_SPEC)
    # 主字体缺西文（纯 CJK 回退字体就是这样）→ 挂一个拉丁伴字体；没有就靠内置点阵
    _STATE["latin_face"] = None
    latin_note = ""
    if not (face.has_glyph("v") and face.has_glyph("0") and face.has_glyph("A")):
        lp = latin_font()
        if lp:
            try:
                _STATE["latin_face"] = Face(lp, sizes[0])
                latin_note = " + 拉丁伴字体 %s" % _STATE["latin_face"].label()
            except OSError:
                pass
    _STATE["enabled"] = True
    _STATE["reason"] = "%s | %s%s" % (face.label(), path, latin_note)
    return True, _STATE["reason"]


def active_module(size):
    """给 ui/draw.py 用：有真字体就返回模块替身，否则 None（调用方回退点阵）。"""
    if not _STATE["enabled"]:
        return None
    mod = _STATE["mods"].get(size)
    if mod is None and _STATE.get("face") is not None:
        # 没预先建过这个字号（例如小说字号设成 20）-> 现场建一个（同一个字体文件）
        try:
            mod = FontModule(_STATE["face"], size)
            _STATE["mods"][size] = mod
        except Exception:
            return None
    return mod


def is_active():
    return bool(_STATE["enabled"])


def font_label():
    return _STATE["reason"]


def active_path():
    face = _STATE.get("face")
    return face.path if face is not None else None


def close():
    try:
        disk_flush_all()
    except Exception:
        pass
    face = _STATE.get("face")
    if face is not None:
        try:
            face.close()
        except Exception:
            pass
    lat = _STATE.get("latin_face")
    if lat is not None:
        try:
            lat.close()
        except Exception:
            pass
    _STATE.update({"face": None, "latin_face": None, "mods": {}, "enabled": False})


def prefetch(size, text, limit=60):
    """预热若干字符的字形（只在 tick 里小批量调用）。返回这次真渲染了几个。

    为什么要它：小说翻页实测瓶颈**不是绘制**，而是"这页有几百个字是第一次出现"
    （每字约 0.1ms，板上还要 ×10）—— 提前在空闲时烤好，翻页就跟手了。
    """
    mod = active_module(size)
    if mod is None:
        return 0
    n = 0
    gm = mod.GLYPHS
    for ch in text:
        if ch.isspace() or gm.has(ch):
            continue
        if mod.render(ch, False) is not None:
            n += 1
        if n >= limit:
            break
    return n


def prewarm(text):
    """预热：把界面固定文案先渲染进缓存，避免第一帧卡顿。返回 (字数, 毫秒)。"""
    import time
    mods = list(_STATE["mods"].values())
    if not mods:
        return 0, 0.0
    t0 = time.time()
    seen = set()
    for ch in text:
        if ch in seen or ch.isspace():
            continue
        seen.add(ch)
        for mod in mods:
            mod.render(ch, False)
    return len(seen), (time.time() - t0) * 1000.0


def selftest(path=None, size=16):
    """自检：结构体布局对不对。返回 (ok, 说明)。**任何异常都算 ok=False**。"""
    path = resolve_font("auto") if path is None else path
    if not path:
        return False, "没找到字体文件"
    try:
        face = Face(path, size)
    except OSError as e:
        return False, "加载失败：%s" % e
    try:
        mod = FontModule(face, size)
        inks = []
        for ch in "喵派说频鑫":        # 走 CJK 路径的字（ASCII 在下面单独查）
            data = mod.GLYPHS[ch]
            if data is None:
                return False, "渲染 %r 失败（结构体布局可能不匹配）" % ch
            inks.append(Face.ink(data))
        if mod.GLYPHS[" "] is not None:
            return False, "半角空格不该有字形"
        # ASCII：走完整回退链（主字体 → 拉丁伴字体 → 内置点阵）。
        # ★这条是"版本号变 uuuuuu"事故的回归断言：不同字符绝不能渲染成同一张位图
        #   （主字体缺西文又不判 has_glyph 时，所有 ASCII 都是同一张 .notdef）。
        got = [mod.ASCII[c] for c in "v0A4."]
        if any(g is None for g in got):
            return False, "ASCII 一个都没渲染出来（主字体缺西文，又没伴字体/点阵兜底）"
        if len(set(got)) < 3:
            return False, "不同 ASCII 渲染成了同一张位图（notdef？）"
        a, d = face.metrics()
        return True, "%s | 墨点 %s | asc/desc=%d/%d" % (face.label(), inks, a, d)
    except Exception as e:
        return False, "自检异常：%r" % e
    finally:
        face.close()


if __name__ == "__main__":
    ok, detail = selftest()
    print("fontft 自检: %s  %s" % ("OK" if ok else "FAIL", detail))
    raise SystemExit(0 if ok else 1)
