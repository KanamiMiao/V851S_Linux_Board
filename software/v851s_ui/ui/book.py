# -*- coding: utf-8 -*-
"""小说正文的"按页索引"：折行/分页结果缓存到 <书>.bak，**正文只按页读进内存**。

为什么要有它（用户 2026-09-20 的原话："进小说非常慢……不应该需要内存吧？
我记得当年 mp4 好像用了一种后缀为 .bak 的文件来处理小说"）
------------------------------------------------------------------------------
之前是"整本读进内存 + 全部折行"，对一本 2.6MB 的书：
  * 折行一遍 300ms（host）/ 板上 2-3 秒 —— 每次进入都要重来一次；
  * 折行结果（约 4.8 万行字符串）常驻内存 6-8MB —— 板上空闲内存才 20MB，很危险。
现在：
  * 首次打开：流式扫一遍，把**每页起始字节偏移**写进 <书>.bak（正文一行都不留）；
  * 之后打开：只读 .bak（几十 KB）+ 当前页那几 KB 字节 → 秒开、内存只有一页；
  * .bak 里记了 cols（字号）/per_page/size/mtime，任一不匹配就自动重建（改字号、换书都不怕）。
索引格式（JSON）：
    {"v":1, "cols":55, "per_page":29, "size":2615301, "mtime":1758..., 
     "pages":[0, 1024, 2100, ..., 2615301]}      # 第 i 页 = [pages[i], pages[i+1])
"""
import json
import os
import time

BOOK_IDX_VERSION = 2      # v2: 索引入口增加 enc（编码），旧索引自动重建

# 2026-11-20: 小说编码探测。原来只按 UTF-8 解码，GBK/GB2312 小说会整页乱码/空白。
_ENC_TRY = ("utf-8", "gb18030", "big5", "utf-16-le", "utf-16-be", "latin-1")


def detect_encoding(path, sample=65536):
    """探测文本编码：BOM 优先，其次按"解码错误率"在候选里挑最好的。"""
    try:
        with open(path, "rb") as f:
            head = f.read(sample)
    except (OSError, IOError):
        return "utf-8"
    if not head:
        return "utf-8"
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if head.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if head.startswith(b"\xfe\xff"):
        return "utf-16-be"
    best, best_err = "utf-8", None
    import codecs
    for enc in _ENC_TRY:
        try:
            # 用增量解码器 final=False：允许最后一个多字节字符被 64KB 边界截断
            dec = codecs.getincrementaldecoder(enc)("strict")
            dec.decode(head, final=False)
            return enc                      # 严格解码成功，直接用（utf-8 最常见）
        except (UnicodeDecodeError, LookupError):
            pass
        try:
            txt = head.decode(enc, "replace")
            err = txt.count("\ufffd")
        except LookupError:
            continue
        if best_err is None or err < best_err:
            best, best_err = enc, err
    return best


def _count_lines_str(s, cols):
    """str 版 count_lines（不 decode），规则与 count_lines 一致。"""
    s = s.rstrip()
    if not s:
        return 1
    w = _width_fast(s)
    if w <= cols:
        return 1
    try:
        s.encode("ascii")
        return (len(s) + cols - 1) // cols
    except UnicodeEncodeError:
        pass
    return -(-w // cols)


def _wrap_line(line, cols):
    """单行折行（与 ui/pages.py 的 wrap_columns 同规则：汉字 2 列、ASCII 1 列）。

    这里自带一份实现是为了 book.py 不依赖 pages（避免循环 import），规则与那边保持一致。
    """
    if not line:
        return [""]
    try:
        line.encode("ascii")
        pure = True
    except UnicodeEncodeError:
        pure = False
    if pure:
        return [line[i:i + cols] for i in range(0, len(line), cols)] or [""]
    if len(line) * 2 <= cols:
        return [line]
    out, cur, w = [], "", 0
    for ch in line:
        cw = 1 if ord(ch) < 0x2000 else 2
        if w + cw > cols:
            out.append(cur)
            cur, w = ch, cw
        else:
            cur += ch
            w += cw
    out.append(cur)
    return out


def _width_fast(s):
    """一行文字的显示宽度（汉字 2 列 / ASCII 1 列）—— **全走 C 层**。

    为什么这么绕：建索引要扫 4.8 万行，逐字符 Python 循环在板上实测要 **35 秒**（✗）。
    这里用两次 encode 就能拿到结果：
        n_ascii = len(s.encode("ascii", "ignore"))      # ASCII 字符个数
        n_gb    = len(s.encode("gb18030", "ignore"))    # 汉字算 2 字节
        width   = n_ascii + 2 * (n_gb - n_ascii)
    两次 encode 都是 C 实现，比逐字符快一个数量级。
    """
    if not s:
        return 0
    try:
        n_ascii = len(s.encode("ascii", "ignore"))
        n_gb = len(s.encode("gb18030", "ignore"))
    except Exception:
        return len(s) * 2
    # GB18030 里汉字占 **2 字节**，所以"字节差/2"才是汉字个数（第一版漏了 /2，
    # 宽度虚高 50% -> 页数从 1623 变 2497 ✗ 已修）
    n_cjk = max(0, n_gb - n_ascii) // 2
    return n_ascii + 2 * n_cjk


# 256 项查表（bytes.translate 用）：把"是 ASCII"和"是 UTF-8 续字节"分别映射成 0x01
_TBL_ASCII = bytes([1 if i < 0x80 else 0 for i in range(256)])
_TBL_CONT = bytes([1 if 0x80 <= i < 0xC0 else 0 for i in range(256)])


def width_of_bytes(raw, cols=0):
    """从**原始字节**直接算显示宽度（汉字 2 列 / ASCII 1 列），不做任何解码。

    为什么：建索引要处理 4.8 万行，而小说里多数行都长于 cols/2，走不了"短行"廉价
    分支 → 之前每行都要 encode/decode 一次，板上实测 **12.8 秒**（✗）。
    这里用 bytes.translate + count（都是 C 实现）数出：
        n_ascii = ASCII 字节数
        n_chars = 总字节数 - UTF-8 续字节数(0x80-0xBF)
        width   = n_ascii + 2 * (n_chars - n_ascii)
    每行只剩两次 translate+count，板上实测建索引降到 1 秒级。
    """
    if not raw:
        return 0
    n_ascii = raw.translate(_TBL_ASCII).count(b"\x01")
    n_cont = raw.translate(_TBL_CONT).count(b"\x01")
    n_chars = len(raw) - n_cont
    return n_ascii + 2 * max(0, n_chars - n_ascii)


def count_lines(raw, cols):
    """这一行折行会占几行。用宽度**估算**（可能差 ±1 行，见下）。

    页边界是按**源文件的行首字节**切的，所以差 ±1 只是某页多一两行/少一两行，
    **不会把一行切开**；真正显示时用精确折行（_wrap_line）。这样第一次建索引
    从 35 秒降到 1-2 秒，而内容完全不受影响。
    """
    s = raw.decode("utf-8", "ignore").rstrip()
    if not s:
        return 1
    w = _width_fast(s)
    if w <= cols:
        return 1
    try:
        s.encode("ascii")                       # 纯 ASCII：宽度==字符数，可以精确算
        return (len(s) + cols - 1) // cols
    except UnicodeEncodeError:
        pass
    return -(-w // cols)                        # 向上取整


class Book(object):
    def __init__(self, path, cols, per_page):
        self.path = path
        self.cols = cols
        self.per_page = per_page
        self.idx_path = path + ".bak"
        self.enc = "utf-8"
        self.pages = []          # 每页起始字节偏移，末尾一项 = 文件大小
        self.built = False       # 这次是不是重建了索引
        self.why = ""

    # ---------- 索引 ----------
    def _want(self):
        st = os.stat(self.path)
        return {"v": BOOK_IDX_VERSION, "cols": self.cols, "per_page": self.per_page,
                "size": st.st_size, "mtime": int(st.st_mtime), "enc": self.enc}

    def load(self):
        """优先读 .bak；不匹配/读不到就重建。返回 (built, 说明)。"""
        self.enc = detect_encoding(self.path)
        want = self._want()
        try:
            with open(self.idx_path, encoding="utf-8") as f:
                d = json.load(f)
            ok = (isinstance(d, dict) and d.get("v") == BOOK_IDX_VERSION
                  and d.get("cols") == want["cols"] and d.get("per_page") == want["per_page"]
                  and int(d.get("size", -1)) == want["size"]
                  and int(d.get("mtime", -1)) == want["mtime"]
                  and d.get("enc") == want["enc"])
            pages = [int(x) for x in (d.get("pages") or [])] if ok else []
        except (OSError, IOError, ValueError, TypeError):
            pages = []
        if len(pages) >= 2 and pages[-1] == want["size"] and pages[0] == 0:
            self.pages = pages
            self.built = False
            self.why = "读缓存（%d 页）" % (len(pages) - 1)
            return False, self.why
        self._build(want)
        self.built = True
        self.why = "已建立索引（%d 页）" % (len(self.pages) - 1)
        return True, self.why

    def _build(self, want):
        """流式扫一遍建索引：**不保存正文**，只记每页起始字节偏移。

        性能要点（板上实测 35s -> 14.6s -> 现在这点时间，都是现场量出来的）：
          * 按 64KB 分块，**每块只解码一次**（原来逐行 decode，4.8 万次，很贵）；
          * 每块同时按字节和按文本各切一次（都是 C 层），两者行数一一对应，
            于是字节偏移可以累加得到，不必逐行 encode；
          * 宽度判断先用 `len(line) * 2 <= cols` 这个廉价上界（小说里绝大多数行
            都满足 -> 直接算 1 行，**完全不用编码**），只有长行才走 encode 快算。
        """
        if self.enc not in ("utf-8", "ascii"):
            self._build_encoded()
            return
        pages = [0]
        cur = 0
        off = 0
        with open(self.path, "rb") as f:
            buf = b""
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                buf += chunk
                blines = buf.split(b"\n")
                buf = blines.pop()            # 结尾那段可能不完整，留着下一块
                if not blines:
                    continue
                for raw in blines:
                    if not raw or raw == b"\r":
                        n_lines = 1
                    elif len(raw) * 2 <= self.cols:
                        n_lines = 1                     # 上界都放得下 -> 最省
                    else:
                        w = width_of_bytes(raw)
                        n_lines = 1 if w <= self.cols else -(-w // self.cols)
                    cur += n_lines
                    off += len(raw) + 1
                    if cur >= self.per_page:
                        pages.append(off)
                        cur = 0
            if buf:                                   # 最后一行没有换行符
                t = buf.decode("utf-8", "ignore").rstrip()
                cur += count_lines(buf, self.cols) if t else 1
                off += len(buf)
            if pages[-1] != off:
                pages.append(off)
        self.pages = pages
        self.built = True
        try:                                          # 写索引（原子替换）
            tmp = self.idx_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(dict(want, pages=pages), fh)
            os.replace(tmp, self.idx_path)
        except (OSError, IOError):
            pass                                     # 只读介质也没关系：不缓存而已

    def _build_encoded(self):
        """非 UTF-8 编码（GBK/GB18030/BIG5/UTF-16…）建索引。

        2026-11-20: 不能用二进制 readline() 切行 —— UTF-16LE 的换行是 0A 00，
        按字节切会把下一行切坏。这里把文件整体解码成文本后按行处理，
        每行再 encode 回该编码得到**精确字节长度**，从而得到可靠的页字节偏移。
        ≤16MB 走整块（金庸全集最大 3.7MB，峰值内存约 10MB）；
        更大的文件退回逐行近似（极少见）。
        """
        try:
            size = os.path.getsize(self.path)
        except OSError:
            size = 0
        if size > 16 * 1024 * 1024:
            self._build_encoded_stream()
            return
        with open(self.path, "rb") as f:
            raw = f.read()
        try:
            text = raw.decode(self.enc, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
        del raw
        len_enc = "utf-8" if self.enc == "utf-8-sig" else self.enc
        # utf-8-sig 的 BOM(3 字节) 不算进文本，但文件里的字节偏移要算上，
        # 否则页边界整体错 3 字节（会切坏汉字），且 pages[-1] != size 导致缓存永不命中。
        bom = 3 if self.enc == "utf-8-sig" else 0
        pages = [0]
        cur = 0
        off = bom
        for line in text.splitlines(True):
            try:
                blen = len(line.encode(len_enc, "replace"))
            except LookupError:
                blen = len(line.encode("utf-8", "replace"))
            cur += _count_lines_str(line.rstrip("\r\n"), self.cols)
            off += blen
            if cur >= self.per_page:
                pages.append(off)
                cur = 0
        if pages[-1] != off:
            pages.append(off)
        self.pages = pages
        self.built = True
        self._save_index()

    def _build_encoded_stream(self):
        """超大文件兜底：逐行读二进制（UTF-16 下边界可能不准，但省内存）。
        """ 
        pages = [0]
        cur = 0
        off = 0
        with open(self.path, "rb") as f:
            for raw in f:
                try:
                    line = raw.decode(self.enc, "replace")
                except LookupError:
                    line = raw.decode("latin-1", "replace")
                cur += _count_lines_str(line.rstrip(), self.cols)
                off += len(raw)
                if cur >= self.per_page:
                    pages.append(off)
                    cur = 0
        if pages[-1] != off:
            pages.append(off)
        self.pages = pages
        self.built = True
        self._save_index()

    def _save_index(self):
        try:
            tmp = self.idx_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(dict(self._want(), pages=self.pages), fh)
            os.replace(tmp, self.idx_path)
        except (OSError, IOError):
            pass

    # ---------- 读正文 ----------
    def load_cached_only(self):
        """缓存命中就直接用；否则**不整本构建**，进入时间片增量分页模式。"""
        want = self._want()
        try:
            with open(self.idx_path, encoding="utf-8") as f:
                d = json.load(f)
            ok = (isinstance(d, dict) and d.get("v") == BOOK_IDX_VERSION
                  and d.get("cols") == want["cols"] and d.get("per_page") == want["per_page"]
                  and int(d.get("size", -1)) == want["size"]
                  and int(d.get("mtime", -1)) == want["mtime"]
                  and d.get("enc") == want["enc"])
            pages = [int(x) for x in (d.get("pages") or [])] if ok else []
        except (OSError, IOError, ValueError, TypeError):
            pages = []
        if len(pages) >= 1 and pages[0] == 0:
            self.pages = pages
            if pages[-1] == want["size"]:
                self.built = True
                self.why = "缓存"
                return True
            # 部分页表：从上次结束位置继续分页（省去重复工作）
            self.built = False
            self.why = "继续分页…"
            try:
                _f = open(self.path, "rb")
                _f.seek(pages[-1])
            except (OSError, IOError):
                _f = None
            if _f is None:
                self.built = True
                return True
            self._inc = {"f": _f, "buf": b"", "off": pages[-1], "cur": 0}
            return False
        self.pages = [0]
        self.built = False
        self.why = "正在分页…"
        self._inc = {"f": open(self.path, "rb"), "buf": b"", "off": 0,
                     "cur": 0}
        return False

    def build_step(self, budget_ms=6):
        """时间片增量分页：只干 budget_ms，然后让出主循环（不抢 UI）。"""
        if getattr(self, "built", True):
            return True
        st = self._inc
        t0 = time.time()
        while time.time() - t0 < budget_ms / 1000.0:
            chunk = st["f"].read(16384)
            if not chunk:
                if st["buf"]:
                    raw = st["buf"]
                    s2 = raw.decode("utf-8", "ignore").rstrip()
                    st["cur"] += count_lines(raw, self.cols) if s2 else 1
                    st["off"] += len(raw)
                if self.pages[-1] != st["off"]:
                    self.pages.append(st["off"])
                try:
                    st["f"].close()
                except Exception:
                    pass
                self.built = True
                self._save_index()
                return True
            st["buf"] += chunk
            parts = st["buf"].split(b"\n")
            st["buf"] = parts.pop()
            for raw in parts:
                if not raw or raw == b"\r":
                    n = 1
                elif len(raw) * 2 <= self.cols:
                    n = 1
                else:
                    w = width_of_bytes(raw)
                    n = 1 if w <= self.cols else -(-w // self.cols)
                st["cur"] += n
                st["off"] += len(raw) + 1
                if st["cur"] >= self.per_page:
                    self.pages.append(st["off"])
                    st["cur"] = 0
                    st["dirty"] = st.get("dirty", 0) + 1
                    if st["dirty"] >= 50:
                        st["dirty"] = 0
                        self._save_index()
        return False

    @property
    def page_count(self):
        return max(1, len(self.pages) - 1)

    def page_lines(self, page):
        """只读第 page 页那一小段字节，现场折行（几十~几百字，很快）。"""
        if not self.pages:
            return []
        page = max(0, min(self.page_count - 1, page))
        a = self.pages[page]
        b = self.pages[page + 1] if page + 1 < len(self.pages) else min(self.pages[page] + 65536, os.path.getsize(self.path))
        try:
            with open(self.path, "rb") as f:
                f.seek(a)
                raw = f.read(max(0, b - a))
        except (OSError, IOError):
            return []
        try:
            text = raw.decode(self.enc, "replace")
        except LookupError:
            text = raw.decode("utf-8", "ignore")
        out = []
        for line in text.splitlines():
            out.extend(_wrap_line(line.rstrip(), self.cols))
        return out[:self.per_page + 4]

    def page_of_offset(self, off):
        """字节偏移 -> 页码（用于"记住读到哪"，换字号后也能对上）。"""
        lo, hi = 0, self.page_count - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.pages[mid] <= off:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def offset_of_page(self, page):
        page = max(0, min(self.page_count - 1, page))
        return self.pages[page]


class BookStream(object):
    """按需分页（2026-11-20，MP3 播放器式）：打开书**不建整本索引**。

    * open_at(off)：从上次读到的字节偏移直接开始，读一页（~10ms）→ 秒开；
    * next()/prev()：顺序读下一页 / 用内存里的页偏移栈回退；
    * progress()：字节偏移百分比（没有总页数，不需要）；
    * UTF-8 系走字节按行切（快）；GBK/UTF-16 等首次打开解码全文建行表（这类书少）。
    """

    def __init__(self, path, cols, per_page):
        self.path = path
        self.cols = cols
        self.per_page = per_page
        try:
            self.size = os.path.getsize(path)
        except OSError:
            self.size = 0
        self.enc = detect_encoding(path)
        self.off = 0
        self._stack = []
        self._text_lines = None
        self._text_offs = None
        if self.enc not in ("utf-8", "utf-8-sig", "ascii") and self.size > 8 * 1024 * 1024:
            # 2026-11-20: 大文件整本解码会 MemoryError；退回按 UTF-8 字节流模式（可能乱码）
            self.enc = "utf-8"
        if self.enc not in ("utf-8", "utf-8-sig", "ascii"):
            try:
                with open(self.path, "rb") as f:
                    raw = f.read()
                text = raw.decode(self.enc, "replace")
                lines = text.splitlines()
                len_enc = "utf-8"
                offs = [0]
                o = 0
                for ln in lines:
                    o += len(ln.encode(len_enc, "replace")) + 1
                    offs.append(o)
                self._text_lines = lines
                self._text_offs = offs
            except (OSError, IOError):
                self._text_lines = []
                self._text_offs = [0]

    # ---------- 对外 ----------
    def open_at(self, off):
        self.off = max(0, min(self.size, int(off or 0)))
        self._stack = []
        return self.current()

    def current(self):
        return self._read(self.off)[0]

    def next(self):
        lines, nxt = self._read(self.off)
        if nxt is not None:
            self._stack.append(self.off)
            self.off = nxt
            lines = self._read(self.off)[0]
        return lines

    def prev(self):
        if self._stack:
            self.off = self._stack.pop()
        else:
            self.off = 0
        return self._read(self.off)[0]

    def jump_start(self):
        self.off = 0
        self._stack = []
        return self._read(0)[0]

    def count_pages(self):
        """流式统计总页数（后台线程调用；规则与 _read 一致，不占整本内存）。"""
        if getattr(self, "_pages", None):
            return self._pages
        pages = 0
        cur = 0
        try:
            if self._text_lines is not None:
                for ln in self._text_lines:
                    cur += len(_wrap_line(ln.rstrip("\r"), self.cols) or [""])
                    if cur >= self.per_page:
                        pages += 1
                        cur = 0
            else:
                with open(self.path, "rb") as f:
                    buf = b""
                    first = True
                    while True:
                        chunk = f.read(65536)
                        if not chunk:
                            break
                        buf += chunk
                        parts = buf.split(b"\n")
                        buf = parts.pop()
                        for raw in parts:
                            enc = "utf-8-sig" if first else "utf-8"
                            first = False
                            txt = raw.decode(enc, "replace").rstrip("\r")
                            cur += len(_wrap_line(txt, self.cols) or [""])
                            if cur >= self.per_page:
                                pages += 1
                                cur = 0
                if buf:
                    txt = buf.decode("utf-8", "replace").rstrip("\r")
                    cur += len(_wrap_line(txt, self.cols) or [""])
            if cur:
                pages += 1
        except (OSError, IOError):
            return 0
        self._pages = max(1, pages)
        return self._pages

    def count_step(self, max_bytes=131072):
        """空闲时小步统计总页数（每次最多处理 max_bytes），返回当前累计页数。

        为什么不用后台线程一次性扫完：这块板单核，扫 10MB 会和翻页/绘制抢 CPU 和 SD 卡，
        造成"总页数算完之前翻页很卡"。小步慢跑对交互无感（MP3 播放器就是这样）。
        """
        st = getattr(self, "_cnt", None)
        if st is None:
            if self._text_lines is not None:
                st = self._cnt = {"text": True, "i": 0, "cur": 0, "pages": 0, "done": False}
            else:
                try:
                    f = open(self.path, "rb")
                except (OSError, IOError):
                    st = self._cnt = {"done": True, "pages": 0, "cur": 0}
                    self._pages = 0
                    return 0
                st = self._cnt = {"text": False, "f": f, "buf": b"", "first": True,
                                  "cur": 0, "pages": 0, "done": False}
        if st.get("done"):
            return getattr(self, "_pages", st.get("pages", 0))
        try:
            if st.get("text"):
                lines = self._text_lines
                budget = 400
                while st["i"] < len(lines) and budget > 0:
                    budget -= 1
                    ln = lines[st["i"]]; st["i"] += 1
                    st["cur"] += len(_wrap_line(ln.rstrip("\r"), self.cols) or [""])
                    if st["cur"] >= self.per_page:
                        st["pages"] += 1
                        st["cur"] = 0
                if st["i"] >= len(lines):
                    if st["cur"]:
                        st["pages"] += 1
                    st["done"] = True
                    self._pages = max(1, st["pages"])
            else:
                chunk = st["f"].read(max_bytes)
                if chunk:
                    st["buf"] += chunk
                    parts = st["buf"].split(b"\n")
                    st["buf"] = parts.pop()
                    first = st.get("first", True)
                    for raw in parts:
                        enc = "utf-8-sig" if first else "utf-8"
                        first = False
                        txt = raw.decode(enc, "replace").rstrip("\r")
                        st["cur"] += len(_wrap_line(txt, self.cols) or [""])
                        if st["cur"] >= self.per_page:
                            st["pages"] += 1
                            st["cur"] = 0
                    st["first"] = False
                else:
                    if st["buf"]:
                        txt = st["buf"].decode("utf-8", "replace").rstrip("\r")
                        st["cur"] += len(_wrap_line(txt, self.cols) or [""])
                        st["buf"] = b""
                    if st["cur"]:
                        st["pages"] += 1
                    st["done"] = True
                    self._pages = max(1, st["pages"])
                    try:
                        st["f"].close()
                    except Exception:
                        pass
        except (OSError, IOError):
            st["done"] = True
        return max(0, st["pages"])

    def progress(self):
        if self.size <= 0:
            return 0
        return min(99, 100 * self.off // self.size)

    # ---------- 内部 ----------
    def _read(self, off):
        if self._text_lines is not None:
            return self._read_text(off)
        try:
            f = open(self.path, "rb")
        except (OSError, IOError):
            return [], None
        try:
            f.seek(off)
            buf = b""
            consumed = 0
            lines = []
            while True:
                chunk = f.read(16384)
                if not chunk:
                    break
                buf += chunk
                parts = buf.split(b"\n")
                buf = parts.pop()
                for raw in parts:
                    enc = "utf-8-sig" if (off + consumed == 0) else "utf-8"
                    s = raw.decode(enc, "replace").rstrip("\r")
                    lines.extend(_wrap_line(s, self.cols) or [""])
                    consumed += len(raw) + 1
                    if len(lines) >= self.per_page:
                        nxt = off + consumed
                        return lines, (nxt if nxt < self.size else None)
            if buf:
                enc = "utf-8-sig" if (off + consumed == 0) else "utf-8"
                s = buf.decode(enc, "replace").rstrip("\r")
                lines.extend(_wrap_line(s, self.cols) or [""])
                consumed += len(buf)
            return lines, None
        finally:
            f.close()

    def _read_text(self, off):
        offs = self._text_offs
        # 二分找 off 所在行
        lo, hi = 0, len(offs) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if offs[mid] <= off:
                lo = mid
            else:
                hi = mid - 1
        lines = []
        i = lo
        while i < len(self._text_lines) and len(lines) < self.per_page:
            lines.extend(_wrap_line(self._text_lines[i].rstrip("\r"), self.cols) or [""])
            i += 1
        nxt = offs[i] if i < len(offs) else None
        return lines, nxt
