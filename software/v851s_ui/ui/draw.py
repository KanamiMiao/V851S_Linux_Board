# -*- coding: utf-8 -*-
"""绘制原语：文本（8x8 ASCII 放大 + 16/24 中文点阵）、图标（ASCII 点阵图）、居中绘制。

性能做法：每个字形/图标按"行"构造 bytearray 后一次性切片赋值，不做逐像素调用。
"""
from . import colors as C
from .font8x8 import FONT, FIRST_CHAR, LAST_CHAR, GLYPH_W, GLYPH_H

try:
    from . import cjk16
except ImportError:                      # 还没生成字库时退化（空字库）
    cjk16 = None
try:
    from . import cjk24
except ImportError:
    cjk24 = None

# 字形位图缓存 / 逐行像素缓存（板上 CPU 逐字重算太慢）
_CELL_CACHE = {}
_ROW_CACHE = {}
_ICON_CACHE = {}
# 按"行"分桶的字形缓存：_ROWMAP[(size,fg,bg)][y][ch] = 该字第 y 行的像素字节
# （让整行文字能用 map()+join 一次拼出来，见 _rowmap 的说明）
_ROWMAP = {}
ROWMAP_MAX = 6
_ROW_CACHE_MAX = 4000
_CACHE_STAT = {"miss": 0}
# 2026-11-27 性能优化：字形"打包位图"缓存 + 颜色展开表
#   _PACKED_CACHE[(ch,size)] = (cw, h, packed_bytes, rowbytes) —— 与颜色无关，只算一次
#   _COLOR_TBL[(fg,bg)] = 256 项的表：每个字节 -> 8 个像素的 RGBA（32 字节）
_PACKED_CACHE = {}
_COLOR_TBL = {}
_COLOR_TBL_MAX = 8
# 每个字节值里置位的 bit（MSB 在左）：用于快速把 1bpp 行展开成 x 列表
_BITS_X = tuple(tuple(k for k in range(8) if (b >> (7 - k)) & 1) for b in range(256))


def cache_stat():
    return {"cell": len(_CELL_CACHE), "row": len(_ROW_CACHE),
            "icon": len(_ICON_CACHE), "row_miss": _CACHE_STAT["miss"]}


def _cjk_mod(size):
    """取字模块：**真字体优先**（FreeType 渲染，设置里可切换），失败回退内置点阵表。

    三级回退链：真字体 → 点阵表 → '?'。fontft 里的任何异常（字体文件没了、
    FreeType 结构体对不上、库里没有 libfreetype）都在这里被吃掉，界面照旧能画。
    """
    try:
        from . import fontft
        mod = fontft.active_module(size)
        if mod is not None:
            return mod
    except Exception:
        pass
    if size == 16:
        return cjk16
    if size == 24:
        return cjk24
    return None


def clear_caches():
    """清字形/逐行/图标缓存。**换字体或换配色后必须调**，否则旧字形会一直留在屏上。"""
    _CELL_CACHE.clear()
    _ROW_CACHE.clear()
    _PACKED_CACHE.clear()
    _COLOR_TBL.clear()
    _GLYPH_OK.clear()
    _SAN_CACHE.clear()
    _ROWMAP.clear()
    _ICON_CACHE.clear()


def text_width(size, s):
    """整串宽度（px）：ASCII 半角 = size/2，中文全角 = size。"""
    s = sanitize(s, size)
    w = 0
    for ch in s:
        w += _cell_w(ch, size)
    return w


# 2026-11-27：字体缺字回退表。楷体（kai-ukai）没有 ▶⏸●○…·—★✓→↓ 等符号，
# 以前会画成 "?"（音乐播放符号、网络状态点、提示栏的"—"都中招）。
# 这里按字体实际有没有该字形来判断：缺了就用 ASCII 替代，避免出现问号。
_SYM_FALLBACK = {
    "▶": ">", "◀": "<", "⏸": "||", "⏵": ">",
    "●": "*", "○": "o", "■": "#", "□": "[]", "▪": "*", "▫": "o",
    "…": "...", "·": ".", "—": "-", "–": "-", "―": "-", "―": "-",
    "★": "*", "☆": "*", "♪": "~", "♫": "~", "※": "*",
    "×": "x", "±": "+/-", "°": "度", "％": "%",
    "→": "->", "←": "<-", "↑": "^", "↓": "v", "⇒": "=>",
    "✓": "OK", "✗": "x", "√": "OK",
    # 中文弯引号在楷体里没有字形 -> 用「」（这个字体有），比 ASCII 引号好看
    "“": "「", "”": "」", "‘": "「", "’": "」",
    "〈": "<", "〉": ">", "｜": "|", "／": "/", "～": "~",
}
_GLYPH_OK = {}          # (size, ch) -> 字体是否有该字形
_SAN_CACHE = {}         # (size, s) -> 替换后的字符串
_SAN_MAX = 2000


def _font_has(ch, size):
    """当前字号字体是否真有这个字形（结果缓存，避免每帧重复查 FreeType）。"""
    key = (size, ch)
    v = _GLYPH_OK.get(key)
    if v is not None:
        return v
    try:
        mod = _cjk_mod(size)
        if mod is None:
            v = False
        else:
            face = getattr(mod, "face", None)
            if face is not None:
                v = bool(face.has_glyph(ch))
            elif ord(ch) < 128:
                v = True
            else:
                v = ch in getattr(mod, "GLYPHS", {})
    except Exception:
        v = True           # 判断失败就按"有"处理，别乱替换用户文字
    if len(_GLYPH_OK) > 4000:
        _GLYPH_OK.clear()
    _GLYPH_OK[key] = v
    return v


def sanitize(s, size):
    """把字体缺失的符号换成 ASCII 替代（没有替代就换 '?'），避免屏幕上出现问号。"""
    if not s:
        return s
    key = (size, s)
    cached = _SAN_CACHE.get(key)
    if cached is not None:
        return cached
    out = []
    changed = False
    for ch in s:
        if ord(ch) < 128 or _font_has(ch, size):
            out.append(ch)
        else:
            out.append(_SYM_FALLBACK.get(ch, "?"))
            changed = True
    res = "".join(out) if changed else s
    if len(_SAN_CACHE) > _SAN_MAX:
        _SAN_CACHE.clear()
    _SAN_CACHE[key] = res
    return res


# 零宽/格式字符（BOM、零宽空格等）也算空白：否则会走"缺字回退 ?"，
# 小说文本开头带 UTF-8 BOM 时就会多出一个问号。
_FORMAT_BLANK = frozenset("\ufeff\u200b\u200c\u200d\u200e\u200f\u2060")


def _is_blank(ch):
    """空白字符：ASCII 空格按半角，其余（全角空格/制表符/不换行空格/零宽字符）按全角空白。"""
    return ch == " " or ch == "\u3000" or ch in _FORMAT_BLANK or ch.isspace()


def _blank_w(ch, size):
    return max(1, size // 2) if ch == " " else size


def _cell_w(ch, size):
    if _is_blank(ch):
        return _blank_w(ch, size)
    if FIRST_CHAR <= ord(ch) <= LAST_CHAR:
        mod = _cjk_mod(size)
        if mod is not None and getattr(mod, "ASCII_NATIVE", False) and ch in mod.ASCII:
            return mod.ASCII_W
        return max(1, size // 2)
    return size


def _put_row(scr, x, y, buf_row, bg, fg=None):
    """把一行像素数据写到屏幕。buf_row 是 bytearray（已含 fg/bg）。

    走 scr.put_row：屏幕 180° 倒装时在这里做行镜像（旋转成本很小）。
    """
    if y < 0 or y >= scr.h:
        return
    scr.put_row(y, x, buf_row)


def _rowbuf(width, bg, fg, xs):
    """构造一行像素：底 bg，xs 列涂 fg。"""
    rowbuf = bytearray(bg.to_bytes(4, "little") * width)
    if xs:
        b = fg.to_bytes(4, "little")
        for x in xs:
            o = x * 4
            if 0 <= o < len(rowbuf):
                rowbuf[o:o + 4] = b
    return rowbuf


def _rows_from_bits(data, w, h, rowbytes):
    """把 1bpp 位图转成 rows[y] = (x...) 形式。

    2026-11-27：逐 bit 判断改成查 _BITS_X 表（板上实测 2.24ms/字 -> ~0.3ms/字），
    一页 250 个新字能省 ~0.5s。
    """
    rows = []
    for r in range(h):
        off = r * rowbytes
        xs = []
        for b in range(rowbytes):
            byte = data[off + b]
            if byte:
                base = b * 8
                for k in _BITS_X[byte]:
                    x = base + k
                    if x < w:
                        xs.append(x)
        rows.append(tuple(xs))
    return rows


def _cell_ascii(ch, size):
    """ASCII 半角：优先用生成的 size/2 x size 点阵；没有就回退 8x8 拉伸。"""
    mod = _cjk_mod(size)
    if mod is not None and getattr(mod, "ASCII_NATIVE", False) and ch in mod.ASCII:
        return mod.ASCII_W, size, _rows_from_bits(mod.ASCII[ch], mod.ASCII_W, size,
                                                  mod.ASCII_ROW_BYTES)
    cw = max(1, size // 2)
    idx = (ord(ch) - FIRST_CHAR) if FIRST_CHAR <= ord(ch) <= LAST_CHAR else (ord('?') - FIRST_CHAR)
    base = idx * GLYPH_H
    rows = []
    for y in range(size):
        bits = FONT[base + (y * GLYPH_H // size)]
        if not bits:
            rows.append(())
            continue
        xs = []
        for x in range(cw):
            if (bits >> (7 - (x * GLYPH_W // cw))) & 1:
                xs.append(x)
        rows.append(tuple(xs))
    return cw, size, rows


def _cell_cjk(ch, size):
    """中文全角字形：size x size 点阵。返回 (size, size, rows)。"""
    mod = _cjk_mod(size)
    if mod is None or ch not in mod.GLYPHS:
        return None
    data = mod.GLYPHS[ch]
    rb = mod.ROW_BYTES
    rows = []
    for r in range(size):
        bits = data[r * rb:(r + 1) * rb]
        xs = []
        for b in range(rb):
            byte = bits[b]
            if byte:
                for k in range(8):
                    if byte >> (7 - k) & 1:
                        x = b * 8 + k
                        if x < size:
                            xs.append(x)
        rows.append(tuple(xs))
    return size, size, rows


def _cell(ch, size):
    """带缓存的字形获取：同一个字只需算一次位图（板上 CPU 慢，缓存收益很大）。"""
    key = (ch, size)
    cell = _CELL_CACHE.get(key)
    if cell is None:
        if _is_blank(ch):
            cell = (_blank_w(ch, size), size, [()] * size)
        elif FIRST_CHAR <= ord(ch) <= LAST_CHAR:
            cell = _cell_ascii(ch, size)
        else:
            cell = _cell_cjk(ch, size)
            if cell is None:
                cell = _cell("?", size)
        _CELL_CACHE[key] = cell
    return cell


def _cell_packed(ch, size):
    """取字形的"打包 1bpp 位图"：(cw, h, data, rowbytes)。与颜色无关，只算一次。

    直接拿字体模块的原始位图（mod.GLYPHS/mod.ASCII），不再经过"x 列表"重建，
    这样逐行上色时只需查一张 256 项的颜色表。
    """
    key = (ch, size)
    got = _PACKED_CACHE.get(key)
    if got is not None:
        return got
    cw = h = size
    rb = (size + 7) // 8
    data = None
    if _is_blank(ch):
        cw = _blank_w(ch, size)
        rb = (cw + 7) // 8
        data = bytes(rb * h)
    elif True:
        mod = _cjk_mod(size)
        if mod is not None:
            try:
                if (FIRST_CHAR <= ord(ch) <= LAST_CHAR
                        and getattr(mod, "ASCII_NATIVE", False) and ch in mod.ASCII):
                    data = mod.ASCII[ch]
                    cw = mod.ASCII_W
                    h = size
                    rb = mod.ASCII_ROW_BYTES
                elif ch in mod.GLYPHS:
                    data = mod.GLYPHS[ch]
                    cw = size
                    h = size
                    rb = mod.ROW_BYTES
            except Exception:
                data = None
    if data is None:
        # 回退：从 _cell 的 x 列表重建（空格/内置点阵/缺字都走这里）
        cell = _cell(ch, size)
        if cell is None:
            cell = _cell("?", size)
        cw, h, rows = cell
        rb = (cw + 7) // 8
        buf = bytearray(rb * h)
        for r, xs in enumerate(rows):
            off = r * rb
            for x in xs:
                if 0 <= x < cw:
                    buf[off + (x >> 3)] |= 1 << (7 - (x & 7))
        data = bytes(buf)
    res = (cw, h, data, rb)
    if len(_PACKED_CACHE) > 5000:
        _PACKED_CACHE.clear()
    _PACKED_CACHE[key] = res
    return res


def _color_tbl(fg, bg):
    """(fg,bg) -> 256 项展开表：字节值 -> 8 像素 RGBA 字节。"""
    key = (fg, bg)
    tbl = _COLOR_TBL.get(key)
    if tbl is None:
        fg_b = fg.to_bytes(4, "little")
        bg_b = bg.to_bytes(4, "little")
        tbl = []
        for v in range(256):
            row = bytearray(32)
            for k in range(8):
                row[k * 4:k * 4 + 4] = fg_b if (v >> (7 - k)) & 1 else bg_b
            tbl.append(bytes(row))
        if len(_COLOR_TBL) >= _COLOR_TBL_MAX:
            _COLOR_TBL.clear()
        _COLOR_TBL[key] = tbl
    return tbl


def _row_cache_get(ch, size, fg, bg, rows, cw):
    """把"某字符某配色的逐行像素"缓存下来（避免每帧重建 bytearray）。

    2026-11-27 性能优化：原来逐行调 _rowbuf（Python 循环逐个墨点赋 4 字节，
    板上 2ms/字）改成"打包位图 + 颜色展开表"（约 0.05ms/字）。
    """
    key = (ch, size, fg, bg)
    cached = _ROW_CACHE.get(key)
    if cached is None:
        try:
            _pcw, ph, pdata, prb = _cell_packed(ch, size)
            tbl = _color_tbl(fg, bg)
            need = cw * 4
            # 2026-11-27：整块位图一次展开（每个字节查表得 8 像素），再按行切片。
            # 原来每行一次 join（22 次），现在 1 次 join + 22 次切片，板上实测快约 2 倍。
            full = b"".join(tbl[b] for b in pdata)
            stride = prb * 32
            cached = [full[r * stride:r * stride + need] for r in range(ph)]
        except Exception:
            if rows is None:
                _c, _h, rows = _cell(ch, size)
            cached = [bytes(_rowbuf(cw, bg, fg, xs)) for xs in rows]
        if len(_ROW_CACHE) > _ROW_CACHE_MAX:
            _ROW_CACHE.clear()
        _ROW_CACHE[key] = cached
        _CACHE_STAT["miss"] += 1
    return cached


def glyph(scr, x, y, size, ch, fg, bg=None):
    """画单个字符，返回宽度。bg=None 表示不铺底（透明）。"""
    cw, ch_h, rows = _cell(ch, size)
    if bg is not None:
        rowbytes = _row_cache_get(ch, size, fg, bg, rows, cw)
        for r, rb in enumerate(rowbytes):
            _put_row(scr, x, y + r, rb, bg, fg)
    else:
        # 透明绘制（bg=None）：**把同一行相邻像素合并成连续段**，一次赋值画完。
        # ★原来是"每个墨点调一次 scr.rect"—— 小说翻页实测一页 2.3 万次调用、占 0.145s/0.2s，
        #   就是"翻页好卡"的真凶（2026-09-20 cProfile 抓到的）。
        for r, xs in enumerate(rows):
            if not xs:
                continue
            start = prev = xs[0]
            for ox in xs[1:]:
                if ox == prev + 1:
                    prev = ox
                    continue
                _run(scr, x + start, y + r, prev - start + 1, fg)
                start = prev = ox
            _run(scr, x + start, y + r, prev - start + 1, fg)
    return cw


def text(scr, x, y, size, s, fg, bg=None):
    """从左到右绘制字符串，返回总宽度。y 为字形顶部。

    性能关键（板上实测）：整串一次性合成，**每行只做 1 次切片赋值**。
    逐字逐行赋值时，一个 10 字符的串要 160 次赋值（ARM 上约 150ms/页）；
    按行拼接后只需 size 次（16 次），速度差 10 倍以上。
    """
    s = sanitize(s, size)
    if bg is None:
        w = 0
        for ch in s:
            w += glyph(scr, x + w, y, size, ch, fg, None)
        return w
    return _text_block(scr, x, y, size, s, fg, bg)


def _text_block(scr, x, y, size, s, fg, bg):
    total = 0
    for ch in s:
        total += _cell_w(ch, size)
    if total <= 0:
        return 0
    maps = _rowmap(size, fg, bg, s)
    buf = scr.buf
    sw = scr.w
    sh = scr.h
    get = [m.__getitem__ for m in maps]        # 取一次，别在循环里取
    for r in range(size):
        yy = y + r
        if yy < 0 or yy >= sh:
            continue
        # ★这里原来是 b"".join(p[r] for p in parts)：每行 50 次 Python 生成器迭代，
        #   605 字的一页要跑 1.7 万次 → 板上实测 130ms/页（小说翻页"好卡"的真凶）。
        #   换成 map(C 层取字典)+join 后，同样的活只要零头。
        line = b"".join(map(get[r], s))
        xx = x
        n = len(line)
        if xx < 0:
            line = line[-xx * 4:]
            xx = 0
            n = len(line)
        if xx + n // 4 > sw:
            line = line[:(sw - xx) * 4]
            n = len(line)
        if n <= 0:
            continue
        scr.put_row(yy, xx, line)
    return total


def _rowmap(size, fg, bg, s):
    """按\"行\"分桶的字形行缓存：`maps[y][ch]` = 该字第 y 行的像素字节。

    为什么要多这一层：`_row_cache_get` 是 `(ch,size,fg,bg) -> [16 行]`，取一行要
    `parts[i][r]`（Python 层下标）；而这里把同一行的所有字放在一个 dict 里，
    就能用 `map(dict.__getitem__, s)` + `join` 全走 C 层。
    内存和 `_ROW_CACHE` 共享同一批 bytes（不复制），只是多几个 dict 的键。
    """
    key = (size, fg, bg)
    maps = _ROWMAP.get(key)
    if maps is None:
        maps = [dict() for _ in range(size)]
        if len(_ROWMAP) >= ROWMAP_MAX:
            _ROWMAP.clear()                    # 简单策略：整组清掉重建（字形行还在 _ROW_CACHE 里）
        _ROWMAP[key] = maps
    m0 = maps[0]
    for ch in s:
        if ch in m0:
            continue
        # 2026-11-27：这里原来调 _cell(ch) 是为了拿 rows，但新的上色路径根本不用 rows，
        # 而 _cell 内部要把 1bpp 位图展开成 x 列表（板上 ~3.4ms/字，一页 220 个字=0.76s！）。
        # 直接取 packed 的宽度即可，冷页绘制因此快了一大截。
        cw = _cell_packed(ch, size)[0]
        rb = _row_cache_get(ch, size, fg, bg, None, cw)
        for y in range(size):
            maps[y][ch] = rb[y]
    return maps


def text_center(scr, cx, y, size, s, fg, bg=None):
    w = text_width(size, s)
    return text(scr, cx - w // 2, y, size, s, fg, bg)


def text_right(scr, right_x, y, size, s, fg, bg=None):
    w = text_width(size, s)
    return text(scr, right_x - w, y, size, s, fg, bg)


def _run(scr, x, y, n, color):
    """水平像素段填充（透明绘制用，把连续像素合并成一次赋值）。"""
    if n <= 0 or y < 0 or y >= scr.h:
        return
    if x < 0:
        n += x
        x = 0
    if x + n > scr.w:
        n = scr.w - x
    if n <= 0:
        return
    scr.put_row(y, x, color.to_bytes(4, "little") * n)


def icon(scr, x, y, art, fg, bg=None, scale=1):
    """画 ASCII 点阵图标。art 为字符串列表，'#' 亮，'.' 暗/透明。返回 (w,h)。"""
    h = len(art)
    w = max(len(r) for r in art) if h else 0
    if h == 0 or w == 0:
        return 0, 0
    key = (id(art), fg, bg, scale)
    rows = _ICON_CACHE.get(key)
    if rows is None:
        rows = []
        for row in art:
            if bg is None:
                # 透明：把连续亮像素合并成"段"（每段一次赋值，比逐像素快得多）
                runs = []
                c = 0
                n = len(row)
                while c < n:
                    if row[c] == "#":
                        start = c
                        while c < n and row[c] == "#":
                            c += 1
                        runs.append((start * scale, (c - start) * scale))
                    else:
                        c += 1
                rows.append(tuple(runs))
            else:
                rowbuf = bytearray(bg.to_bytes(4, "little") * (w * scale))
                b = fg.to_bytes(4, "little")
                for c in range(len(row)):
                    if row[c] == "#":
                        for k in range(scale):
                            o = (c * scale + k) * 4
                            rowbuf[o:o + 4] = b
                rows.append(bytes(rowbuf))
        if len(_ICON_CACHE) > 512:
            _ICON_CACHE.clear()
        _ICON_CACHE[key] = rows
    if bg is None:
        for r, runs in enumerate(rows):
            for k in range(scale):
                yy = y + r * scale + k
                for (rx, rn) in runs:
                    _run(scr, x + rx, yy, rn, fg)
    else:
        for r, rb in enumerate(rows):
            for k in range(scale):
                _put_row(scr, x, y + r * scale + k, rb, bg, fg)
    return w * scale, h * scale


def icon_size(art, scale=1):
    h = len(art)
    w = max(len(r) for r in art) if h else 0
    return w * scale, h * scale


def icon_center(scr, cx, y, art, fg, bg=None, scale=1):
    w, h = icon_size(art, scale)
    icon(scr, cx - w // 2, y, art, fg, bg, scale)
    return w, h


def hline_dashed(scr, x0, x1, y, color, dash=4, gap=4):
    x = x0
    while x <= x1:
        scr.hline(x, min(x + dash - 1, x1), y, color)
        x += dash + gap
